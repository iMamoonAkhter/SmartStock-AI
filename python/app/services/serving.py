"""Reviewed own-store releases and read-only forecast/coverage snapshots.

Only the new serving tables are written here. Inventory remains authoritative.
"""

import hashlib
import logging
from dataclasses import asdict
from datetime import UTC, date, timedelta
from decimal import ROUND_CEILING, Decimal
from uuid import uuid4

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import get_database_engine
from app.core.ml_admission import cpu_is_busy, serialized_cpu_admission
from app.models import (
    InventoryBatch,
    MLEvaluationResult,
    MLForecastPoint,
    MLForecastRun,
    MLModelActivationEvent,
    MLModelRelease,
    MLModelVersion,
    MLReorderAssessment,
    MLTrainingRun,
    Product,
    Role,
    Store,
)
from app.models.common import utc_now
from app.services import inventory, ml
from app.services.auth import assert_role

logger = logging.getLogger("smartstock")
WARNINGS = ["Estimates describe observed sales, not latent customer demand; stockouts may suppress labels.",
            "Seven full store-local days are estimated; the first date can be today. No partial-day prorating or confidence interval is claimed.",
            "Historical error and signed bias do not guarantee any product's future accuracy."]


def release_policy():
    from app.ml.serving import ReleasePolicy
    settings = get_settings()
    return ReleasePolicy(max_source_age_days=settings.ml_release_max_source_age_days,
                         max_wape=settings.ml_release_max_wape,
                         max_abs_bias_ratio=settings.ml_release_max_abs_bias_ratio,
                         min_history_days=settings.ml_baseline_min_days)


class _CurrentRead:
    """Current locking reads avoid an auth-established repeatable-read snapshot."""
    def __init__(self, session):
        self.session = session

    def execute(self, statement):
        return self.session.execute(statement.with_for_update().execution_options(populate_existing=True))


def _source(session, store_id, *, current=False):
    from app.ml.data import load_store_history
    return load_store_history(store_id, _CurrentRead(session) if current else session, get_settings())


def _catalog(session, store_id, *, current=False):
    query = select(Product).where(Product.store_id == store_id, Product.is_active.is_(True)).order_by(Product.id)
    if current:
        query = query.with_for_update().execution_options(populate_existing=True)
    products = session.scalars(query).all()
    identities = [[p.id, p.sku, p.barcode, p.name, p.unit, p.category_id, p.is_active] for p in products]
    return products, hashlib.sha256(ml.canonical(identities)).hexdigest()


def _lock(session, store_id):
    session.scalar(select(Store.id).where(Store.id == store_id).with_for_update())


def _find(session, model, context, record_id, *, lock=False):
    query = select(model).where(model.id == record_id, model.store_id == context.store.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(query)
    if row is None:
        raise ml.MLNotFound("Record not found.")
    return row


def _hash(payload, **extra):
    return hashlib.sha256(ml.canonical(payload.model_dump(mode="json", exclude={"request_key"}) | extra)).hexdigest()


def _existing(session, model, admin, key, fingerprint):
    row = session.scalar(select(model).where(model.store_id == admin.store.id,
        model.created_by_user_id == admin.user.id, model.request_key == key).with_for_update().execution_options(populate_existing=True))
    if row is not None and row.request_hash != fingerprint:
        raise ml.MLConflict("This request key already identifies a different immutable intent.")
    return row


def _as_of(store, instant, cutoff):
    now = utc_now().replace(tzinfo=UTC)
    if instant > now or instant < now - timedelta(minutes=15):
        raise ml.MLInvalid("Review a current as_of timestamp (within fifteen minutes); future timestamps are unavailable.")
    local_day = instant.astimezone(inventory.store_zone(store)).date()
    if (local_day - cutoff).days != 1 or (local_day - cutoff).days > get_settings().ml_release_max_source_age_days:
        raise ml.MLInvalid("The explicitly attested fully observed cutoff must precede the store-local day and satisfy the configured freshness limit.")
    return local_day


def _validate_source(session, admin, *, cutoff, as_of, fingerprint, current=False):
    from app.ml.data import DatasetError
    from app.ml.serving import validate_release_dataset
    local_day = _as_of(admin.store, as_of, cutoff)
    source = _source(session, admin.store.id, current=current)
    products, catalog_hash = _catalog(session, admin.store.id, current=current)
    if source.fingerprint != fingerprint:
        raise ml.MLConflict("The imported history changed. Review and evaluate the new source snapshot before releasing or forecasting.")
    try:
        qa = validate_release_dataset(source, store_id=admin.store.id, cutoff=cutoff,
            as_of_date=local_day, product_ids=[p.id for p in products], policy=release_policy())
    except DatasetError as error:
        raise ml.MLInvalid(str(error)) from None
    return source, products, catalog_hash, qa


def _release_stale(session, release, store, *, current=False):
    from app.ml.data import DatasetError
    try:
        source = _source(session, store.id, current=current)
        _, catalog_hash = _catalog(session, store.id, current=current)
        age = (inventory.local_date(store) - release.training_cutoff).days
        return (source.fingerprint != release.dataset_fingerprint or catalog_hash != release.catalog_fingerprint
                or age != 1 or age > get_settings().ml_release_max_source_age_days)
    except DatasetError:
        return True


def release_detail(session, release, store, *, check_stale=True, stale_override=None):
    is_stale = (_release_stale(session, release, store) if check_stale else False) if stale_override is None else stale_override
    return {"id": release.id, "source_version_id": release.source_version_id, "source_run_id": release.source_run_id,
            "selected_candidate": release.selected_candidate, "status": release.status, "horizon": release.horizon,
            "training_cutoff": release.training_cutoff.isoformat(), "as_of": ml.iso(release.as_of),
            "dataset_fingerprint": release.dataset_fingerprint, "catalog_fingerprint": release.catalog_fingerprint,
            "qa": release.qa, "policy": release.policy, "warnings": WARNINGS + list((release.qa or {}).get("warnings", [])),
            "error_summary": release.error_summary, "stage_history": release.stage_history,
            "created_at": ml.iso(release.created_at), "completed_at": ml.iso(release.completed_at),
            "activated_at": ml.iso(release.activated_at), "is_stale": is_stale,
            "can_activate": release.status in {"READY", "INACTIVE"} and not is_stale,
            "artifact_registered": bool(release.artifact_reference and release.artifact_checksum),
            "manifest_checksum": release.artifact_checksum,
            "artifact_verification_policy": "Verified at release completion; hashes and native schema are rechecked on activation and inference."}


def _active(session, store_id, *, lock=False):
    query = select(MLModelRelease).where(MLModelRelease.store_id == store_id, MLModelRelease.active_horizon == 7)
    return session.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)


def active_model(session, context):
    admin = assert_role(session, context, Role.ADMIN)
    row = _active(session, admin.store.id)
    return {"active_release": release_detail(session, row, admin.store) if row else None}


def eligibility(session, context):
    from app.ml.data import DatasetError
    admin = assert_role(session, context, Role.ADMIN)
    today = inventory.local_date(admin.store)
    products, catalog_hash = _catalog(session, admin.store.id)
    active = _active(session, admin.store.id)
    response = {"status": "INELIGIBLE", "can_generate": False, "reason": "Import authentic complete daily sales before requesting an evaluated store model.",
                "horizon": 7, "supported_horizons": [7], "store_local_date": today.isoformat(),
                "fully_observed_through": None, "last_observed_date": None, "attestation_required": True,
                "history_fingerprint": None, "catalog_fingerprint": catalog_hash, "products": [],
                "warnings": WARNINGS, "active_release": release_detail(session, active, admin.store) if active else None,
                "policy": asdict(release_policy()), "import_url": "/app/imports/sales"}
    try:
        source = _source(session, admin.store.id)
    except DatasetError as error:
        response["reason"] = str(error)
        return response
    response.update(history_fingerprint=source.fingerprint, fully_observed_through=source.quality.get("last_date"),
                    last_observed_date=source.quality.get("last_date"))
    series = {row["series_id"]: row for row in source.quality.get("series", [])}
    all_ok = bool(products) and bool(series)
    for product in products:
        item = series.get(f"product:{product.id}", {})
        last = date.fromisoformat(item["last_date"]) if item.get("last_date") else None
        ok = (bool(item) and not item.get("missing_days") and item.get("observations", 0) >= get_settings().ml_baseline_min_days
              and last is not None and (today - last).days == 1)
        response["products"].append({"product_id": product.id, "product_name": product.name, "sku": product.sku,
            "eligible": ok, "reason": "Complete fresh observed history; evaluated release still required." if ok else "Missing, stale, partial-day, gapped or insufficient observed history.",
            "observations": item.get("observations", 0), "last_date": item.get("last_date"), "missing_days": item.get("missing_days")})
        all_ok = all_ok and ok
    # Inactive/deleted SKU history also requires explicit reevaluation, not omission.
    all_ok = all_ok and set(series) == {f"product:{p.id}" for p in products}
    if all_ok:
        response.update(status="NO_ACTIVE_RELEASE", reason="Review a completed store evaluation, create an immutable release, then explicitly activate it.")
        if active is not None:
            stale = response["active_release"]["is_stale"]
            response.update(status="STALE" if stale else "READY", can_generate=not stale,
                            reason="The active release/source changed or aged; reevaluate and explicitly release fresh history." if stale else "Ready for a reviewed seven-day estimate using the active own-store release.")
    return response


def _page(session, model, admin, serializer, page, page_size):
    condition = model.store_id == admin.store.id
    total = session.scalar(select(func.count()).select_from(model).where(condition)) or 0
    rows = session.scalars(select(model).where(condition).order_by(model.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return ml.page_result([serializer(row) for row in rows], total, page, page_size)


def releases(session, context, *, page=1, page_size=20):
    from app.ml.data import DatasetError
    admin = assert_role(session, context, Role.ADMIN)
    try:
        source = _source(session, admin.store.id)
        _, catalog_hash = _catalog(session, admin.store.id)
        today = inventory.local_date(admin.store)
        def serializer(row):
            stale = (row.dataset_fingerprint != source.fingerprint or row.catalog_fingerprint != catalog_hash
                     or (today - row.training_cutoff).days != 1)
            return release_detail(session, row, admin.store, stale_override=stale)
    except DatasetError:
        def serializer(row):
            return release_detail(session, row, admin.store, stale_override=True)
    return _page(session, MLModelRelease, admin, serializer, page, page_size)


def get_release(session, context, record_id):
    admin = assert_role(session, context, Role.ADMIN)
    return release_detail(session, _find(session, MLModelRelease, admin, record_id), admin.store)


def recover_releases(session, context):
    """Explicit recovery only after heartbeat expiry and a free CPU lock."""
    from sqlalchemy import text
    admin = assert_role(session, context, Role.ADMIN)
    with get_database_engine().connect() as connection:
        acquired = connection.execute(text("SELECT GET_LOCK(:name,0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        if not acquired:
            return {"recovered": 0}
        try:
            _lock(session, admin.store.id)
            rows = session.scalars(select(MLModelRelease).where(MLModelRelease.store_id == admin.store.id,
                MLModelRelease.active_slot == 1).with_for_update().execution_options(populate_existing=True)).all()
            cutoff = utc_now() - timedelta(seconds=get_settings().ml_stale_after_seconds)
            recovered = 0
            for row in rows:
                if (row.heartbeat_at or row.created_at) < cutoff:
                    row.status, row.active_slot, row.completed_at = "FAILED", None, utc_now()
                    row.error_summary = "The release lease expired with no worker owning the CPU lock. Review this failed intent and explicitly request a newly reviewed release."
                    row.stage_history = [*row.stage_history, {"stage": "FAILED", "at": ml.iso(row.completed_at)}]
                    recovered += 1
            session.commit()
            return {"recovered": recovered}
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})


def _evaluated(session, admin, version_id, *, lock=False):
    from app.ml.serving import numerical_json_equal
    version = _find(session, MLModelVersion, admin, version_id, lock=lock)
    run = _find(session, MLTrainingRun, admin, version.training_run_id, lock=lock)
    if version.dataset_type == "reviewed_sales" or run.dataset_type == "reviewed_sales":
        from app.ml.reviewed_data import fail

        fail("Reviewed observed-sales evaluations cannot enter Phase 7 release/refit/inference. This origin requires a separately reviewed release integration.",
             "REVIEWED_RELEASE_UNSUPPORTED", 422)
    if version.dataset_type != "store_history" or run.dataset_type != "store_history":
        raise ml.MLInvalid("Public historical family-level benchmarks cannot become operational store releases.")
    if run.status != "COMPLETED" or run.selected_candidate != version.selected_candidate:
        raise ml.MLInvalid("A completed, validation-selected store evaluation is required.")
    evaluation = session.scalar(select(MLEvaluationResult).where(MLEvaluationResult.store_id == admin.store.id,
        MLEvaluationResult.training_run_id == run.id))
    if evaluation is None:
        raise ml.MLInvalid("The evaluated seven-day evidence is unavailable.")
    manifest = ml.verified_artifact(run, {"artifact_ref": version.artifact_reference, "manifest_sha256": version.artifact_checksum})
    if (manifest.get("selection", {}).get("candidate") != version.selected_candidate
            or manifest.get("features") != version.features or manifest.get("encoders") != version.encoders
            or manifest.get("model_sha256") != version.model_checksum
            or manifest.get("model_ref") != version.model_reference
            or manifest.get("dependency_versions") != version.dependency_versions
            or not numerical_json_equal(manifest.get("metrics"), version.metrics)
            or manifest.get("hyperparameters") != version.hyperparameters):
        raise ml.MLInvalid("The evaluated model metadata no longer matches its verified immutable artifact.")
    return version, run, evaluation.result, manifest


def publish_release_task(release_id, task_id):
    from app.core.redis_client import get_redis_client
    from app.workers.celery_app import celery_app
    if not get_redis_client().ping():
        raise ml.MLUnavailable("The release queue is unavailable.")
    celery_app.send_task("smartstock.ml.release_model", args=[release_id], task_id=task_id, queue="smartstock_ml", retry=False)


@serialized_cpu_admission
def create_release(session, context, version_id, payload):
    from app.ml.data import DatasetError
    from app.ml.serving import review_evaluation
    admin = assert_role(session, context, Role.ADMIN)
    fingerprint = _hash(payload, source_version_id=version_id)
    _lock(session, admin.store.id)
    previous = _existing(session, MLModelRelease, admin, payload.request_key, fingerprint)
    if previous is not None:
        return release_detail(session, previous, admin.store), False
    if not payload.review_acknowledged:
        raise ml.MLInvalid("An administrator must explicitly review error, bias, missing-day and stockout risks before release.")
    if cpu_is_busy(session):
        raise ml.MLConflict("A CPU experiment or release is already queued or running. Review its durable state first.")
    version, run, result, manifest = _evaluated(session, admin, version_id, lock=True)
    if run.dataset_fingerprint != payload.data_fingerprint:
        raise ml.MLConflict("This evaluation does not represent the reviewed current source snapshot.")
    source, _, catalog_hash, data_qa = _validate_source(session, admin, cutoff=payload.fully_observed_through,
        as_of=payload.as_of, fingerprint=payload.data_fingerprint, current=True)
    try:
        qa = review_evaluation(result, manifest, source, policy=release_policy(), review_acknowledged=True)
    except DatasetError as error:
        raise ml.MLInvalid(str(error)) from None
    row = MLModelRelease(store_id=admin.store.id, created_by_user_id=admin.user.id, source_version_id=version.id,
        source_run_id=run.id, selected_candidate=version.selected_candidate, training_cutoff=payload.fully_observed_through,
        as_of=payload.as_of.astimezone(UTC).replace(tzinfo=None, microsecond=0), dataset_fingerprint=payload.data_fingerprint,
        catalog_fingerprint=catalog_hash, request_key=payload.request_key, request_hash=fingerprint, task_id=str(uuid4()),
        status="QUEUED", active_slot=1, qa={"evaluation": qa, "data": data_qa}, policy=asdict(release_policy()),
        stage_history=[{"stage": "QUEUED", "at": ml.iso(utc_now())}])
    session.add(row)
    session.commit()
    session.refresh(row)  # MySQL DateTime(0) is authoritative for replay timestamps.
    try:
        publish_release_task(row.id, row.task_id)
    except Exception as error:  # noqa: BLE001 - broker secrets never escape
        logger.error("release_queue_unavailable", extra={"error_type": type(error).__name__})
        session.rollback()
        current = session.scalar(select(MLModelRelease).where(MLModelRelease.id == row.id).with_for_update().execution_options(populate_existing=True))
        if current.status == "QUEUED" and current.claim_token is None:
            current.status, current.active_slot, current.completed_at = "FAILED", None, utc_now()
            current.error_summary = "The queue did not acknowledge this release. Review persisted status before creating a new intent."
            session.commit()
        raise ml.MLUnavailable("The release queue is unavailable.") from None
    return release_detail(session, row, admin.store), True


def _verify_release(row):
    from app.ml.data import DatasetError
    from app.ml.serving import load_release
    if not row.artifact_reference or not row.artifact_checksum:
        raise ml.MLInvalid("The immutable deployment artifact is unavailable.")
    try:
        model, manifest = load_release(get_settings().ml_artifact_dir, row.artifact_reference, row.artifact_checksum)
    except (DatasetError, OSError, ValueError):
        raise ml.MLInvalid("The deployment artifact failed verification; no activation or estimate was produced.") from None
    if (manifest.get("store_id") != row.store_id or str(manifest.get("release_id")) != str(row.id)
            or manifest.get("source_version_id") != row.source_version_id
            or manifest.get("source_run_id") != row.source_run_id
            or manifest.get("source_fingerprint") != row.dataset_fingerprint
            or manifest.get("cutoff") != row.training_cutoff.isoformat()
            or manifest.get("selected_candidate") != row.selected_candidate):
        raise ml.MLInvalid("The deployment artifact does not belong to this own-store release.")
    return model, manifest


def change_activation(session, context, release_id, payload, *, activate):
    admin = assert_role(session, context, Role.ADMIN)
    _lock(session, admin.store.id)
    fingerprint = _hash(payload, release_id=release_id, activate=activate)
    previous = session.scalar(select(MLModelActivationEvent).where(MLModelActivationEvent.store_id == admin.store.id,
        MLModelActivationEvent.actor_user_id == admin.user.id, MLModelActivationEvent.request_key == payload.request_key)
        .with_for_update().execution_options(populate_existing=True))
    if previous is not None:
        if previous.request_hash != fingerprint:
            raise ml.MLConflict("This activation request key identifies a different reviewed action.")
        return previous.result_snapshot
    row = _find(session, MLModelRelease, admin, release_id, lock=True)
    if activate:
        if not payload.review_acknowledged:
            raise ml.MLInvalid("Explicit review acknowledgment is required for activation.")
        if row.status not in {"READY", "INACTIVE", "ACTIVE"}:
            raise ml.MLConflict("Only a completed verified deployment release can be activated.")
        if _release_stale(session, row, admin.store, current=True):
            raise ml.MLConflict("The release is stale or incompatible with current history/catalog. Reevaluate and release a fresh snapshot.")
        _verify_release(row)
        old = _active(session, admin.store.id, lock=True)
        if old is not None and old.id != row.id:
            old.status, old.active_horizon = "INACTIVE", None
            session.add(MLModelActivationEvent(store_id=admin.store.id, release_id=old.id, actor_user_id=admin.user.id,
                action="SUPERSEDE", reason=payload.reason))
            session.flush()  # Free the unique nullable horizon before publishing its successor.
        row.status, row.active_horizon, row.activated_at = "ACTIVE", 7, utc_now()
        action = "ACTIVATE"
    else:
        if row.status not in {"READY", "ACTIVE", "INACTIVE"}:
            raise ml.MLConflict("Only a ready deployment release can be deactivated.")
        row.status, row.active_horizon = "INACTIVE", None
        action = "DEACTIVATE"
    session.flush()
    session.refresh(row)
    result = release_detail(session, row, admin.store)
    session.add(MLModelActivationEvent(store_id=admin.store.id, release_id=row.id, actor_user_id=admin.user.id,
        action=action, reason=payload.reason, request_key=payload.request_key, request_hash=fingerprint, result_snapshot=result))
    session.commit()
    return result


def forecast_detail(row):
    return {"id": row.id, "release_id": row.release_id, "status": row.status, "horizon": row.horizon,
            "as_of": ml.iso(row.as_of), "fully_observed_through": row.fully_observed_through.isoformat(),
            "forecast_from": row.forecast_from.isoformat(), "forecast_through": row.forecast_through.isoformat(),
            "dataset_fingerprint": row.dataset_fingerprint, "catalog_fingerprint": row.catalog_fingerprint,
            "created_at": ml.iso(row.created_at), **row.snapshot}


def generate(session, context, payload):
    from app.ml.data import DatasetError
    from app.ml.serving import forecast_release
    admin = assert_role(session, context, Role.ADMIN)
    fingerprint = _hash(payload)
    _lock(session, admin.store.id)
    previous = _existing(session, MLForecastRun, admin, payload.request_key, fingerprint)
    if previous is not None:
        return forecast_detail(previous), False
    release = _find(session, MLModelRelease, admin, payload.release_id, lock=True)
    if release.status != "ACTIVE" or release.active_horizon != 7:
        raise ml.MLConflict("This own-store release is not active.")
    source, products, catalog_hash, data_qa = _validate_source(session, admin, cutoff=payload.fully_observed_through,
        as_of=payload.as_of, fingerprint=payload.data_fingerprint, current=True)
    if (release.training_cutoff != payload.fully_observed_through or release.dataset_fingerprint != source.fingerprint
            or release.catalog_fingerprint != catalog_hash):
        raise ml.MLConflict("The active release no longer matches the reviewed source/catalog/cutoff. Retraining is an explicit operation.")
    model, manifest = _verify_release(release)
    try:
        predictions = forecast_release(source, model, manifest, horizon=7)
    except DatasetError as error:
        raise ml.MLInvalid(str(error)) from None
    expected = {(p.id, payload.fully_observed_through + timedelta(days=day)) for p in products for day in range(1, 8)}
    points = {(item["product_id"], date.fromisoformat(str(item["date"]))): Decimal(item["predicted_quantity"]) for item in predictions}
    if (set(points) != expected or len(predictions) != len(expected)
            or any(not value.is_finite() or value < 0 or value > Decimal("99999999999.999") for value in points.values())):
        raise ml.MLInvalid("The bounded inference output does not match every product and seven evaluated dates.")
    summaries = [{"product_id": p.id, "product_name": p.name, "sku": p.sku, "unit": p.unit,
                  "predicted_quantity": format(sum((qty for (pid, _), qty in points.items() if pid == p.id), Decimal(0)), ".3f"),
                  "warnings": WARNINGS, "data_sufficiency": "COMPLETE_OBSERVED_HISTORY"} for p in products]
    row = MLForecastRun(store_id=admin.store.id, release_id=release.id, created_by_user_id=admin.user.id,
        request_key=payload.request_key, request_hash=fingerprint, horizon=7, status="COMPLETED",
        as_of=payload.as_of.astimezone(UTC).replace(tzinfo=None, microsecond=0), fully_observed_through=payload.fully_observed_through,
        forecast_from=payload.fully_observed_through + timedelta(days=1), forecast_through=payload.fully_observed_through + timedelta(days=7),
        dataset_fingerprint=source.fingerprint, catalog_fingerprint=catalog_hash,
        snapshot={"products": summaries, "warnings": WARNINGS, "qa": {"source": data_qa, "release": release.qa},
                  "release": release_detail(session, release, admin.store, check_stale=False),
                  "target": "estimated observed sales", "rounding": "nonnegative Decimal(14,3), half-up at transport boundary"})
    session.add(row)
    session.flush()
    for (product_id, day), quantity in sorted(points.items()):
        session.add(MLForecastPoint(store_id=admin.store.id, forecast_id=row.id, product_id=product_id,
            forecast_date=day, predicted_quantity=quantity, qa_flags=["OBSERVED_SALES_ESTIMATE", "UNCALIBRATED_UNCERTAINTY"]))
    session.commit()
    session.refresh(row)
    return forecast_detail(row), True


def forecasts(session, context, *, page=1, page_size=20):
    admin = assert_role(session, context, Role.ADMIN)
    return _page(session, MLForecastRun, admin, forecast_detail, page, page_size)


def get_forecast(session, context, record_id):
    admin = assert_role(session, context, Role.ADMIN)
    return forecast_detail(_find(session, MLForecastRun, admin, record_id))


def forecast_points(session, context, record_id, *, page=1, page_size=50, product_id=None):
    admin = assert_role(session, context, Role.ADMIN)
    run = _find(session, MLForecastRun, admin, record_id)
    products = {p["product_id"]: p for p in run.snapshot["products"]}
    if product_id is not None and product_id not in products:
        raise ml.MLNotFound("Product not found in this forecast.")
    conditions = [MLForecastPoint.store_id == admin.store.id, MLForecastPoint.forecast_id == run.id]
    if product_id is not None:
        conditions.append(MLForecastPoint.product_id == product_id)
    total = session.scalar(select(func.count()).select_from(MLForecastPoint).where(*conditions)) or 0
    rows = session.scalars(select(MLForecastPoint).where(*conditions).order_by(MLForecastPoint.product_id, MLForecastPoint.forecast_date)
        .offset((page - 1) * page_size).limit(page_size)).all()
    items = [{"product_id": r.product_id, "product_name": products[r.product_id]["product_name"], "sku": products[r.product_id]["sku"],
              "forecast_date": r.forecast_date.isoformat(), "predicted_quantity": format(r.predicted_quantity, ".3f"), "qa_flags": r.qa_flags} for r in rows]
    return ml.page_result(items, total, page, page_size)


def coverage_projection(predictions, batches, *, start_date, days, safety_stock, unit_step):
    """FEFO simulation: consume each batch once, discard expiry before each day.

    Expiry dates remain sellable on that local date, matching inventory service.
    Gross gap excludes inbound because purchase orders are not implemented.
    """
    remaining = [{"id": b["id"], "expiry": b["expiry"], "quantity": Decimal(b["quantity"])} for b in batches]
    remaining.sort(key=lambda b: (b["expiry"] is None, b["expiry"] or date.max, b["id"]))
    expired, shortage, total, daily = Decimal(0), Decimal(0), Decimal(0), []
    for offset in range(days):
        day = start_date + timedelta(days=offset)
        loss = Decimal(0)
        for batch in remaining:
            if batch["expiry"] is not None and batch["expiry"] < day:
                loss += batch["quantity"]
                batch["quantity"] = Decimal(0)
        expired += loss
        need = predictions[day]
        total += need
        unmet = need
        for batch in remaining:
            taken = min(batch["quantity"], unmet)
            batch["quantity"] -= taken
            unmet -= taken
        shortage += unmet
        daily.append({"date": day.isoformat(), "predicted_quantity": format(need, ".3f"),
                      "expiry_loss": format(loss, ".3f"), "uncovered_quantity": format(unmet, ".3f"),
                      "remaining_sellable": format(sum((b["quantity"] for b in remaining), Decimal(0)), ".3f")})
    leftover = sum((b["quantity"] for b in remaining), Decimal(0))
    gap = shortage + max(Decimal(0), safety_stock - leftover)
    suggested = (gap / unit_step).to_integral_value(rounding=ROUND_CEILING) * unit_step
    if suggested > Decimal("99999999999.999"):
        raise ml.MLInvalid("The projected quantity exceeds supported Decimal precision.")
    return {"forecast_quantity": format(total, ".3f"), "projected_expiry_loss": format(expired, ".3f"),
            "coverage_gap": format(gap, ".3f"), "suggested_quantity": format(suggested, ".3f"), "daily": daily}


def _stock_snapshot(admin, product_id):
    from app.workers.ml_tasks import read_only_session
    # A separate fresh transaction sees committed balances after the store lock,
    # rather than authentication's earlier repeatable-read snapshot.
    with read_only_session() as readonly:
        return inventory.get_product_stock(readonly, admin, product_id).model_dump(mode="json")


def create_assessment(session, context, payload):
    admin = assert_role(session, context, Role.ADMIN)
    fingerprint = _hash(payload)
    _lock(session, admin.store.id)
    previous = _existing(session, MLReorderAssessment, admin, payload.request_key, fingerprint)
    if previous is not None:
        return {"id": previous.id, "created_at": ml.iso(previous.created_at), **previous.snapshot}, False
    run = _find(session, MLForecastRun, admin, payload.forecast_id, lock=True)
    product = _find(session, Product, admin, payload.product_id, lock=True)
    if product.id not in {p["product_id"] for p in run.snapshot["products"]}:
        raise ml.MLNotFound("Product not found in this forecast.")
    release = _find(session, MLModelRelease, admin, run.release_id, lock=True)
    stock = _stock_snapshot(admin, product.id)
    # Read balances from the existing inventory authority and snapshot its real batches.
    batches = session.scalars(select(InventoryBatch).where(InventoryBatch.store_id == admin.store.id,
        InventoryBatch.product_id == product.id).order_by(InventoryBatch.id).with_for_update().execution_options(populate_existing=True)).all()
    today = inventory.local_date(admin.store)
    assumptions = payload.model_dump(mode="json", exclude={"request_key", "forecast_id", "product_id"})
    reasons = []
    status = "PROVISIONAL_MANUAL_REVIEW"
    if (release.status != "ACTIVE" or _release_stale(session, release, admin.store, current=True)
            or run.forecast_from != today or run.dataset_fingerprint != release.dataset_fingerprint):
        reasons.append("STALE_FORECAST")
        status = "STALE_FORECAST"
    if not stock["inventory_initialized"]:
        reasons.append("UNINITIALIZED_STOCK")
        status = "UNINITIALIZED_STOCK"
    for name in ("lead_time_days", "review_period_days", "safety_stock", "unit_step"):
        if getattr(payload, name) is None:
            reasons.append("MISSING_" + name.upper())
    if not payload.full_day_planning_acknowledged:
        reasons.append("FULL_DAY_PLANNING_REQUIRES_EXPLICIT_ACKNOWLEDGMENT")
    days = payload.lead_time_days + payload.review_period_days if payload.lead_time_days is not None and payload.review_period_days is not None else None
    if days is not None and days > 7:
        raise ml.MLInvalid("Lead time plus review period exceeds the validated seven-day horizon.")
    if reasons and status == "PROVISIONAL_MANUAL_REVIEW":
        status = "INSUFFICIENT_INPUTS"
    snapshot = {"forecast_id": run.id, "product_id": product.id, "product_name": product.name, "sku": product.sku,
        "unit": product.unit, "as_of": ml.iso(utc_now()), "status": status, "reasons": reasons, "assumptions": assumptions,
        "stock": stock, "coverage_days": days, "forecast_quantity": None, "projected_expiry_loss": None,
        "coverage_gap": None, "suggested_quantity": None, "daily": [],
        "warnings": WARNINGS + ["Provisional manual review only. No supplier mapping, order, inbound quantity, delivery or stock write is created.",
                                  "Full first-day estimates are treated conservatively as remaining planning needs; no hidden partial-day prorating.",
                                  "Gross coverage gap excludes unknown inbound supply. Review existing commitments manually before purchasing."],
        "batch_snapshot": [{"batch_id": b.id, "remaining_quantity": format(b.remaining_quantity, ".3f"),
                            "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None} for b in batches]}
    if not reasons:
        points = session.scalars(select(MLForecastPoint).where(MLForecastPoint.store_id == admin.store.id,
            MLForecastPoint.forecast_id == run.id, MLForecastPoint.product_id == product.id).order_by(MLForecastPoint.forecast_date)).all()
        predictions = {p.forecast_date: p.predicted_quantity for p in points}
        if not {today + timedelta(days=i) for i in range(days)} <= set(predictions):
            raise ml.MLInvalid("The forecast does not cover every day of the complete planning window.")
        eligible_batches = [{"id": b.id, "expiry": b.expiry_date, "quantity": b.remaining_quantity}
                            for b in batches if b.expiry_date is None or b.expiry_date >= today]
        snapshot.update(coverage_projection(predictions, eligible_batches, start_date=today, days=days,
                                            safety_stock=payload.safety_stock, unit_step=payload.unit_step))
        if Decimal(snapshot["projected_expiry_loss"]) > 0:
            snapshot["warnings"].append("SUPPLY_EXPIRING: stock that expires before later planning dates was discarded during FEFO simulation.")
    row = MLReorderAssessment(store_id=admin.store.id, created_by_user_id=admin.user.id, forecast_id=run.id,
        product_id=product.id, request_key=payload.request_key, request_hash=fingerprint, snapshot=snapshot)
    session.add(row)
    session.commit()
    session.refresh(row)
    return {"id": row.id, "created_at": ml.iso(row.created_at), **row.snapshot}, True


def assessments(session, context, *, page=1, page_size=20):
    admin = assert_role(session, context, Role.ADMIN)
    return _page(session, MLReorderAssessment, admin, lambda r: {"id": r.id, "created_at": ml.iso(r.created_at), **r.snapshot}, page, page_size)


def get_assessment(session, context, record_id):
    admin = assert_role(session, context, Role.ADMIN)
    row = _find(session, MLReorderAssessment, admin, record_id)
    return {"id": row.id, "created_at": ml.iso(row.created_at), **row.snapshot}
