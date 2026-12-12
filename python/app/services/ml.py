"""Authorized ML orchestration with persisted admission, intent and result fencing."""

import hashlib
import json
import logging
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.database import get_database_engine
from app.core.ml_admission import cpu_is_busy, serialized_cpu_admission
from app.models import MLEvaluationResult, MLModelVersion, MLTrainingRun, Role, Store
from app.models.common import utc_now
from app.services.auth import assert_role

logger = logging.getLogger("smartstock")
ACTIVE_STAGES = ("QUEUED", "VALIDATING", "PREPROCESSING", "TRAINING", "EVALUATING", "SAVING")
LABELS = {"favorita": "PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET", "store_history": "CURRENT STORE HISTORICAL SALES",
          "reviewed_sales": "QUALITY-REVIEWED OBSERVED SALES"}
WORKER_LOCK = "smartstock_phase6_ml_worker"
MAX_RESULT_BYTES = 5 * 1024 * 1024


class MLNotFound(ValueError):
    """Missing and foreign records share the same response."""


class MLConflict(ValueError):
    """The intended operation conflicts with durable current state."""


class MLInvalid(ValueError):
    """A safe, bounded request cannot run on the selected dataset."""


class MLUnavailable(RuntimeError):
    """Queue or infrastructure failure; never expose original error text."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def iso(value):
    return value.isoformat() + "Z" if value is not None else None


def quality_aliases(quality):
    result = dict(quality or {})
    result.update(row_count=result.get("observations"), start_date=result.get("first_date"), end_date=result.get("last_date"))
    return result


def manifest(session, context, dataset_type):
    admin = assert_role(session, context, Role.ADMIN)
    from app.ml.data import dataset_manifest

    result = dict(dataset_manifest(dataset_type, admin.store.id, session=session, settings=get_settings()))
    result["quality"] = quality_aliases(result.get("quality"))
    result.setdefault("selection", {})
    result["provenance"] = dict(result.get("provenance") or {})
    result["provenance"].setdefault("label", LABELS[dataset_type])
    result.setdefault("error", None)
    result["eligibility"] = dict(result["eligibility"])
    result["eligibility"].setdefault("warnings", result["quality"].get("warnings", []))
    return result


def datasets(session, context):
    return {"items": [manifest(session, context, item) for item in ("favorita", "store_history")], "horizon": 7, "presets": ["development"]}


def _scope(context):
    return (MLTrainingRun.store_id == context.store.id,
            or_(MLTrainingRun.dataset_type.in_(("store_history", "reviewed_sales")), MLTrainingRun.created_by_user_id == context.user.id))


def _find(session, context, run_id, *, locked=False):
    statement = select(MLTrainingRun).where(MLTrainingRun.id == run_id, *_scope(context))
    if locked:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    run = session.scalar(statement)
    if run is None:
        raise MLNotFound("Training run not found.")
    return run


def stale(run, settings=None):
    settings = settings or get_settings()
    return run.status in ACTIVE_STAGES and (run.heartbeat_at or run.created_at) < utc_now() - timedelta(seconds=settings.ml_stale_after_seconds)


def detail(session, run):
    version_id = session.scalar(select(MLModelVersion.id).where(MLModelVersion.training_run_id == run.id, MLModelVersion.store_id == run.store_id))
    summary = run.result_summary or {}
    snapshot = run.dataset_snapshot or {}
    result = {"id": run.id, "store_id": run.store_id, "created_by_user_id": run.created_by_user_id,
            "dataset_type": run.dataset_type, "provenance_label": LABELS[run.dataset_type],
            "dataset_fingerprint": run.dataset_fingerprint, "dataset": snapshot,
            "request_key": run.request_key, "task_id": run.task_id, "configuration": run.configuration,
            "status": run.status, "stage": run.status, "stage_history": run.stage_history,
            "created_at": iso(run.created_at), "started_at": iso(run.started_at),
            "heartbeat_at": iso(run.heartbeat_at), "completed_at": iso(run.completed_at),
            "runtime_seconds": run.runtime_seconds, "error_summary": run.error_summary,
            "selected_candidate": run.selected_candidate, "selection_reason": run.selection_reason,
            "counts": quality_aliases(summary.get("quality") or snapshot.get("quality")),
            "splits": summary.get("splits", {}), "model_version_id": version_id, "is_stale": stale(run)}
    if run.dataset_type == "reviewed_sales":
        from app.ml.reviewed_data import RELEASE_SUPPORT

        provenance = snapshot.get("provenance", {})
        result.update(reviewed_dataset_id=provenance.get("reviewed_dataset_id"),
                      reviewed_manifest_hash=provenance.get("reviewed_manifest_hash"), release_support=RELEASE_SUPPORT)
    return result


def get_run(session, context, run_id):
    admin = assert_role(session, context, Role.ADMIN)
    return detail(session, _find(session, admin, run_id))


def page_result(items, total, page, page_size):
    return {"items": items, "page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}


def history(session, context, *, page=1, page_size=20, status=None):
    admin = assert_role(session, context, Role.ADMIN)
    conditions = _scope(admin)
    if status is not None:
        conditions = (*conditions, MLTrainingRun.status == status)
    total = session.scalar(select(func.count()).select_from(MLTrainingRun).where(*conditions)) or 0
    runs = session.scalars(select(MLTrainingRun).where(*conditions).order_by(MLTrainingRun.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return page_result([detail(session, run) for run in runs], total, page, page_size)


def append_stage(run, stage):
    run.status = stage
    run.stage_history = [*(run.stage_history or []), {"stage": stage, "at": iso(utc_now())}]


def recover_stale(session, context):
    """Never recover an alive worker, retry automatically, or touch another tenant."""
    admin = assert_role(session, context, Role.ADMIN)
    # A separate checked-out connection owns the MySQL named lock throughout the
    # recovery transaction. A live training worker holds the same lock.
    with get_database_engine().connect() as lock_connection:
        acquired = lock_connection.execute(text("SELECT GET_LOCK(:name, 0)"), {"name": WORKER_LOCK}).scalar()
        if acquired != 1:
            return {"recovered": 0}
        try:
            runs = session.scalars(select(MLTrainingRun).where(*_scope(admin), MLTrainingRun.active_slot == 1).with_for_update().execution_options(populate_existing=True)).all()
            count = 0
            for run in runs:
                if stale(run):
                    append_stage(run, "FAILED")
                    run.active_slot = None
                    run.completed_at = utc_now()
                    run.error_summary = "The worker lease expired while no worker owned the execution lock. Review this failed run and submit a new intended request."
                    count += 1
            session.commit()
            return {"recovered": count}
        finally:
            lock_connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": WORKER_LOCK})


def publish_training_task(run_id, task_id):
    from app.core.redis_client import get_redis_client
    from app.workers.celery_app import celery_app

    if not get_redis_client().ping():
        raise MLUnavailable("The training queue is unavailable.")
    celery_app.send_task("smartstock.ml.train_model", args=[run_id], task_id=task_id, queue="smartstock_ml", retry=False)


@serialized_cpu_admission
def create_run(session, context, payload):
    if payload.dataset_type == "reviewed_sales":
        from app.services.reviewed_training import create_run as create_reviewed_run

        return create_reviewed_run(session, context, payload)
    admin = assert_role(session, context, Role.ADMIN)
    intent = payload.model_dump(exclude={"request_key", "reviewed_dataset_id"})
    request_hash = hashlib.sha256(canonical(intent)).hexdigest()
    # Store-first serialization follows the existing import/inventory convention.
    session.scalar(select(Store).where(Store.id == admin.store.id).with_for_update())
    previous = session.scalar(select(MLTrainingRun).where(
        MLTrainingRun.store_id == admin.store.id, MLTrainingRun.created_by_user_id == admin.user.id,
        MLTrainingRun.request_key == payload.request_key).with_for_update().execution_options(populate_existing=True))
    if previous is not None:
        if previous.request_hash != request_hash:
            raise MLConflict("This request key already represents a different immutable training intent.")
        return detail(session, previous), False
    # Stale jobs are recovered only by the explicit operation, never silently.
    if cpu_is_busy(session):
        raise MLConflict("A training experiment is already queued or running. Review its status or safely recover an expired lease before submitting another request.")
    source = manifest(session, admin, payload.dataset_type)
    if not source["available"] or not source["eligibility"]["can_train"]:
        raise MLInvalid("The selected dataset is not eligible for a seven-day evaluation. Review its data quality and history coverage.")
    if source["fingerprint"] != payload.data_fingerprint:
        raise MLConflict("The dataset snapshot changed. Refresh eligibility, review it, and submit a new intended request.")
    from app.ml.pipeline import validated_config

    config = validated_config({"preset": payload.preset, "horizon": payload.horizon})
    run = MLTrainingRun(store_id=admin.store.id, created_by_user_id=admin.user.id,
                        dataset_type=payload.dataset_type, dataset_fingerprint=source["fingerprint"],
                        dataset_snapshot=source, configuration=config, request_key=payload.request_key,
                        request_hash=request_hash, task_id=str(uuid4()), status="QUEUED", active_slot=1,
                        stage_history=[{"stage": "QUEUED", "at": iso(utc_now())}], result_summary={})
    try:
        session.add(run)
        session.commit()
    except IntegrityError:
        session.rollback()
        # Unique nullable active_slot persists global admission across processes;
        # uniqueness also fences a racing request-key insertion.
        previous = session.scalar(select(MLTrainingRun).where(
            MLTrainingRun.store_id == admin.store.id, MLTrainingRun.created_by_user_id == admin.user.id,
            MLTrainingRun.request_key == payload.request_key).with_for_update())
        if previous is not None and previous.request_hash == request_hash:
            return detail(session, previous), False
        raise MLConflict("A training experiment is already queued or running, or this request key conflicts.") from None
    try:
        publish_training_task(run.id, run.task_id)
    except Exception as error:  # noqa: BLE001 - no broker credentials escape this boundary
        logger.error("ml_queue_publish_failed", extra={"error_type": type(error).__name__, "run_id": run.id})
        session.rollback()
        current = session.scalar(select(MLTrainingRun).where(MLTrainingRun.id == run.id).with_for_update().execution_options(populate_existing=True))
        # A publish acknowledgement can fail after Redis accepted the task.
        # Do not overwrite a worker claim or any completed result.
        if current is not None and current.status == "QUEUED" and current.claim_token is None:
            append_stage(current, "FAILED")
            current.active_slot = None
            current.completed_at = utc_now()
            current.error_summary = "The queue did not acknowledge this request. This intent will not be automatically dispatched again; review its persisted state."
            session.commit()
        raise MLUnavailable("The training queue is unavailable.") from None
    return detail(session, run), True


def _result(session, context, run_id):
    admin = assert_role(session, context, Role.ADMIN)
    run = _find(session, admin, run_id)
    if run.status != "COMPLETED":
        raise MLConflict("Evaluation results are available after this training run completes.")
    result = session.scalar(select(MLEvaluationResult).where(MLEvaluationResult.training_run_id == run.id, MLEvaluationResult.store_id == admin.store.id))
    if result is None:
        raise MLUnavailable("Evaluation results are unavailable.")
    return run, result.result


def metrics(session, context, run_id):
    run, result = _result(session, context, run_id)
    return {"run_id": run.id, "dataset_type": run.dataset_type, "horizon": 7,
            "metrics": result["metrics"], "selection": result["selection"],
            "splits": result["splits"], "quality": quality_aliases(result["quality"]),
            "candidates": [dict(item, params=item.get("params", item.get("hyperparameters", {}))) for item in result["candidates"]], "warnings": result.get("warnings", []),
            "runtime_seconds": run.runtime_seconds}


def evaluation(session, context, run_id, *, page=1, page_size=50, split=None):
    _, result = _result(session, context, run_id)
    rows = [row for row in result["comparisons"] if split is None or row["split"] == split]
    return page_result(rows[(page - 1) * page_size:page * page_size], len(rows), page, page_size)


def model_detail(version, reviewed_snapshot=None):
    result = {"id": version.id, "run_id": version.training_run_id, "store_id": version.store_id,
            "dataset_type": version.dataset_type, "provenance_label": LABELS[version.dataset_type],
            "format": version.format, "granularity": version.granularity,
            "artifact_reference": version.artifact_reference, "artifact_checksum": version.artifact_checksum,
            "model_reference": version.model_reference, "model_checksum": version.model_checksum,
            "features": version.features, "encoders": version.encoders, "hyperparameters": version.hyperparameters,
            "dependency_versions": version.dependency_versions, "metrics": version.metrics,
            "selected_candidate": version.selected_candidate, "runtime_seconds": version.runtime_seconds,
            "activation_state": version.activation_state, "created_at": iso(version.created_at)}
    if version.dataset_type == "reviewed_sales":
        from app.ml.reviewed_data import RELEASE_SUPPORT

        provenance = (reviewed_snapshot or {}).get("provenance", {})
        result.update(reviewed_dataset_id=provenance.get("reviewed_dataset_id"),
                      reviewed_manifest_hash=provenance.get("reviewed_manifest_hash"), release_support=RELEASE_SUPPORT)
    return result


def models(session, context, *, page=1, page_size=20):
    admin = assert_role(session, context, Role.ADMIN)
    query = select(MLModelVersion).join(MLTrainingRun, MLTrainingRun.id == MLModelVersion.training_run_id).where(*_scope(admin), MLModelVersion.store_id == admin.store.id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(query.order_by(MLModelVersion.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    reviewed_ids = [row.training_run_id for row in rows if row.dataset_type == "reviewed_sales"]
    snapshots = dict(session.execute(select(MLTrainingRun.id, MLTrainingRun.dataset_snapshot).where(
        MLTrainingRun.store_id == admin.store.id, MLTrainingRun.id.in_(reviewed_ids))).all()) if reviewed_ids else {}
    return page_result([model_detail(row, snapshots.get(row.training_run_id)) for row in rows], total, page, page_size)


def get_model(session, context, version_id):
    admin = assert_role(session, context, Role.ADMIN)
    version = session.scalar(select(MLModelVersion).join(MLTrainingRun, MLTrainingRun.id == MLModelVersion.training_run_id).where(
        MLModelVersion.id == version_id, MLModelVersion.store_id == admin.store.id, *_scope(admin)))
    if version is None:
        raise MLNotFound("Model version not found.")
    snapshot = session.scalar(select(MLTrainingRun.dataset_snapshot).where(
        MLTrainingRun.id == version.training_run_id, MLTrainingRun.store_id == admin.store.id)) if version.dataset_type == "reviewed_sales" else None
    return model_detail(version, snapshot)


def verified_artifact(run, artifact, settings=None):
    """Validate server-generated references, hashes, schema and exact run scope."""
    from app.ml.data import PIPELINE_VERSION, checksum
    from app.ml.features import FEATURE_NAMES

    settings = settings or get_settings()
    namespace = "favorita" if run.dataset_type == "favorita" else f"stores/{run.store_id}"
    expected = f"{namespace}/{run.id}/manifest.json"
    if artifact.get("artifact_ref") != expected:
        raise MLInvalid("The generated artifact reference does not belong to this training run.")
    root = Path(settings.ml_artifact_dir).resolve()
    path = root / expected
    if root not in path.resolve().parents or not path.is_file() or path.stat().st_size > 256 * 1024:
        raise MLInvalid("The generated model manifest is unavailable or outside its allowed directory.")
    if checksum(path) != artifact.get("manifest_sha256"):
        raise MLInvalid("The generated model manifest checksum does not match.")
    content = json.loads(path.read_bytes())
    if (content.get("schema_version") != 1 or content.get("pipeline_version") != PIPELINE_VERSION
            or content.get("dataset_type") != run.dataset_type or content.get("fingerprint") != run.dataset_fingerprint
            or content.get("namespace") != namespace or content.get("run_id") != str(run.id)
            or content.get("features") != FEATURE_NAMES or content.get("activation_state") != "EXPERIMENTAL_NOT_ACTIVATED"):
        raise MLInvalid("The generated model manifest schema or provenance does not match this run.")
    model_ref = content.get("model_ref")
    if content.get("format") == "xgboost-json":
        model = root / f"{namespace}/{run.id}/model.json"
        if (model_ref != f"{namespace}/{run.id}/model.json" or root not in model.resolve().parents
                or not model.is_file() or model.stat().st_size > 32 * 1024 * 1024
                or checksum(model) != content.get("model_sha256")):
            raise MLInvalid("The generated native model checksum or reference does not match.")
    elif content.get("format") != "baseline-json" or model_ref is not None:
        raise MLInvalid("Only native XGBoost JSON or a controlled baseline manifest is supported.")
    if run.dataset_type == "reviewed_sales":
        from app.ml.pipeline import _versions, reject_linked_artifact_path
        from app.ml.reviewed_runtime import dataset_identity

        reject_linked_artifact_path(Path(settings.ml_artifact_dir))
        reject_linked_artifact_path(path)
        if model_ref is not None:
            reject_linked_artifact_path(root / model_ref)
        dataset_id, manifest_hash = dataset_identity(run.dataset_snapshot)
        provenance = content.get("dataset_provenance", {})
        expected_provenance = (run.dataset_snapshot or {}).get("provenance", {})
        if (content.get("store_id") != run.store_id or provenance.get("reviewed_dataset_id") != dataset_id
                or provenance.get("reviewed_manifest_hash") != manifest_hash
                or provenance.get("approval_version") != expected_provenance.get("approval_version")
                or provenance != expected_provenance
                or content.get("dependency_versions") != _versions()
                or content.get("hyperparameters") != run.configuration):
            raise MLInvalid("The reviewed artifact's dataset, approval, dependencies or configuration no longer match this experiment.")
    return content | {"artifact_ref": expected, "manifest_sha256": artifact["manifest_sha256"]}
