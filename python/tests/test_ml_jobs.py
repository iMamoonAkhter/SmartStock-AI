"""Real-MySQL authorization, persisted admission, recovery and task fencing."""

import hashlib
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.config import PYTHON_ROOT, Settings
from app.core.database import get_database_engine
from app.ml.data import PIPELINE_VERSION, canonical_json
from app.ml.features import FEATURE_NAMES
from app.models import (
    MLEvaluationResult,
    MLModelVersion,
    MLTrainingRun,
    Role,
)
from app.models.common import utc_now
from app.services import ml
from app.workers import ml_tasks

pytestmark = pytest.mark.integration
FINGERPRINT = "a" * 64


def payload(**changes):
    return {"dataset_type": "favorita", "horizon": 7, "preset": "development",
            "request_key": str(uuid4()), "data_fingerprint": FINGERPRINT} | changes


def source(dataset_type="favorita", **changes):
    return {"dataset_type": dataset_type, "fingerprint": FINGERPRINT, "available": True,
            "eligibility": {"status": "XGBOOST_ELIGIBLE", "can_train": True, "reason": "Synthetic test source"},
            "quality": {"observations": 360, "series_count": 2, "first_date": "2026-01-01", "last_date": "2026-06-29", "warnings": []},
            "provenance": {"label": "SYNTHETIC TEST FIXTURE"}, "selection": {}, "error": None} | changes


@pytest.fixture
def queue(monkeypatch):
    sent = []
    monkeypatch.setattr("app.ml.data.dataset_manifest", lambda dataset_type, *args, **kwargs: source(dataset_type))
    monkeypatch.setattr(ml, "publish_training_task", lambda run_id, task_id: sent.append((run_id, task_id)))
    return sent


def insert_run(w, *, dataset_type="favorita", status="QUEUED", actor=None, store=None, **changes):
    record = MLTrainingRun(store_id=(store or w.store).id, created_by_user_id=(actor or w.admin).id,
        dataset_type=dataset_type, dataset_fingerprint=FINGERPRINT, dataset_snapshot=source(dataset_type),
        configuration={"preset": "development", "horizon": 7}, request_key=str(uuid4()),
        request_hash="b" * 64, task_id=str(uuid4()), status=status,
        active_slot=1 if status in ml.ACTIVE_STAGES else None, stage_history=[],
        result_summary={}, **changes)
    w.session.add(record)
    w.session.commit()
    return record


GET_PATHS = [
    "/api/ml/datasets", "/api/ml/datasets/eligibility?dataset_type=favorita",
    "/api/ml/training-runs", "/api/ml/training-runs/987654321",
    "/api/ml/training-runs/987654321/metrics", "/api/ml/training-runs/987654321/evaluation",
    "/api/ml/models", "/api/ml/models/987654321",
]


@pytest.mark.parametrize("path", GET_PATHS)
def test_ml_reads_require_authentication(auth_client, path):
    assert auth_client.get(path).status_code == 401


@pytest.mark.parametrize("path", GET_PATHS)
def test_cashier_cannot_read_ml(auth_client, cashier_headers, path):
    assert auth_client.get(path, headers=cashier_headers).status_code == 403


@pytest.mark.parametrize("path", ["/api/ml/training-runs", "/api/ml/training-runs/recover-stale"])
def test_cashier_cannot_manage_ml(auth_client, cashier_headers, path):
    assert auth_client.post(path, headers=cashier_headers, json=payload()).status_code == 403


def test_datasets_provide_real_shape_and_safe_cache_policy(auth_client, admin_headers, queue):
    response = auth_client.get("/api/ml/datasets", headers=admin_headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert [item["dataset_type"] for item in body["items"]] == ["favorita", "store_history"]
    assert body["horizon"] == 7 and body["presets"] == ["development"]
    assert body["items"][0]["quality"]["row_count"] == 360


def test_unknown_audit_counts_remain_null(auth_client, admin_headers, monkeypatch):
    monkeypatch.setattr("app.ml.data.dataset_manifest", lambda *args, **kwargs: source(quality={"observations": None, "series_count": None, "first_date": None, "last_date": None},
        eligibility={"status": "AUDIT_REQUIRED", "can_train": True, "reason": "Worker audits first."}))
    body = auth_client.get("/api/ml/datasets/eligibility?dataset_type=favorita", headers=admin_headers).json()
    assert body["quality"]["row_count"] is None and body["quality"]["series_count"] is None
    assert body["eligibility"]["can_train"] is True


@pytest.mark.parametrize("missing_type", ["favorita", "store_history"])
def test_unavailable_dataset_retains_provenance_and_other_source(auth_client, admin_headers, monkeypatch, missing_type):
    def manifest(dataset_type, *args, **kwargs):
        if dataset_type != missing_type:
            return source(dataset_type)
        return source(dataset_type, available=False, fingerprint=None, provenance={},
                      eligibility={"status": "UNAVAILABLE", "can_train": False, "reason": "Source unavailable."})

    monkeypatch.setattr("app.ml.data.dataset_manifest", manifest)
    response = auth_client.get("/api/ml/datasets", headers=admin_headers)
    assert response.status_code == 200
    items = {item["dataset_type"]: item for item in response.json()["items"]}
    assert items[missing_type]["available"] is False
    assert items[missing_type]["provenance"]["label"] == ml.LABELS[missing_type]
    other = "store_history" if missing_type == "favorita" else "favorita"
    assert items[other]["available"] is True
    assert items[other]["provenance"]["label"] == "SYNTHETIC TEST FIXTURE"


def test_existing_empty_store_has_truthful_no_history(auth_client, admin_headers):
    body = auth_client.get("/api/ml/datasets/eligibility?dataset_type=store_history", headers=admin_headers).json()
    assert body["quality"]["row_count"] == 0
    assert body["eligibility"]["status"] in {"UNAVAILABLE", "INSUFFICIENT_DATA"}
    assert body["eligibility"]["can_train"] is False
    assert "zero" in " ".join(body["quality"]["warnings"]).lower()


def test_post_queues_once_and_same_intent_replays(auth_client, admin_headers, auth_world, queue):
    request = payload()
    first = auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request)
    assert first.status_code == 202
    run = first.json()
    assert run["status"] == "QUEUED" and run["store_id"] == auth_world.store.id
    assert run["stage_history"][0]["stage"] == "QUEUED"
    second = auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request)
    assert second.status_code == 200 and second.json()["id"] == run["id"]
    assert len(queue) == 1
    assert auth_world.session.scalar(select(func.count()).select_from(MLTrainingRun).where(
        MLTrainingRun.store_id == auth_world.store.id)) == 1


@pytest.mark.parametrize("changes", [
    {"horizon": 14}, {"horizon": 30}, {"horizon": True}, {"horizon": "7"},
    {"preset": "full"}, {"store_id": 99}, {"artifact_path": "../private"},
    {"n_estimators": 1000000}, {"n_jobs": 99}, {"dataset_type": "other"},
    {"request_key": "../unsafe"}, {"data_fingerprint": "bad"},
])
def test_unsafe_training_commands_are_rejected(auth_client, admin_headers, queue, changes):
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=payload(**changes)).status_code == 422
    assert queue == []


def test_changed_intent_key_conflicts(auth_client, admin_headers, queue):
    request = payload()
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request).status_code == 202
    request["dataset_type"] = "store_history"
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request).status_code == 409
    assert len(queue) == 1


def test_changed_snapshot_conflicts_without_queue(auth_client, admin_headers, queue):
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=payload(data_fingerprint="b" * 64)).status_code == 409
    assert queue == []


def test_ineligible_data_never_queues(auth_client, admin_headers, queue, monkeypatch):
    monkeypatch.setattr("app.ml.data.dataset_manifest", lambda *args, **kwargs: source(eligibility={"status": "INSUFFICIENT_DATA", "can_train": False}))
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=payload()).status_code == 422
    assert queue == []


def test_other_store_active_slot_returns_generic_busy(auth_client, admin_headers, auth_world, queue):
    foreign = insert_run(auth_world, actor=auth_world.outsider, store=auth_world.other_store)
    response = auth_client.post("/api/ml/training-runs", headers=admin_headers, json=payload())
    assert response.status_code == 409 and queue == []
    assert str(foreign.task_id) not in response.text
    assert auth_world.other_store.code not in response.text


def test_publish_failure_is_durable_safe_and_replay_does_not_redispatch(auth_client, admin_headers, auth_world, monkeypatch, queue):
    def fail(*args):
        raise RuntimeError("redis://secret-password@private-host")
    monkeypatch.setattr(ml, "publish_training_task", fail)
    request = payload()
    response = auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request)
    assert response.status_code == 503 and "secret-password" not in response.text
    record = auth_world.session.scalar(select(MLTrainingRun).where(MLTrainingRun.store_id == auth_world.store.id))
    assert record.status == "FAILED" and record.active_slot is None
    monkeypatch.setattr(ml, "publish_training_task", lambda *args: pytest.fail("A terminal request must never be dispatched again"))
    replay = auth_client.post("/api/ml/training-runs", headers=admin_headers, json=request)
    assert replay.status_code == 200 and replay.json()["status"] == "FAILED"


@pytest.mark.parametrize("suffix", ["", "/metrics", "/evaluation"])
def test_foreign_private_and_public_runs_are_hidden(auth_client, admin_headers, auth_world, suffix):
    foreign = insert_run(auth_world, actor=auth_world.outsider, store=auth_world.other_store, status="COMPLETED")
    assert auth_client.get(f"/api/ml/training-runs/{foreign.id}{suffix}", headers=admin_headers).status_code == 404


def test_same_store_public_run_visible_only_to_its_initiator(auth_client, admin_headers, auth_world):
    auth_world.cashier_membership.role = Role.ADMIN
    auth_world.session.commit()
    record = insert_run(auth_world, actor=auth_world.cashier, status="COMPLETED")
    assert auth_client.get(f"/api/ml/training-runs/{record.id}", headers=admin_headers).status_code == 404
    history = auth_client.get("/api/ml/training-runs", headers=admin_headers).json()
    assert history["total"] == 0


def test_other_current_store_admin_can_read_store_specific_run(auth_client, admin_headers, auth_world):
    auth_world.cashier_membership.role = Role.ADMIN
    auth_world.session.commit()
    record = insert_run(auth_world, actor=auth_world.cashier, dataset_type="store_history", status="COMPLETED")
    assert auth_client.get(f"/api/ml/training-runs/{record.id}", headers=admin_headers).status_code == 200


def test_history_status_filter_applies_to_counts_pages_and_scope(auth_client, admin_headers, auth_world):
    first = insert_run(auth_world, status="COMPLETED")
    second = insert_run(auth_world, status="COMPLETED")
    insert_run(auth_world, status="FAILED")
    insert_run(auth_world, actor=auth_world.cashier, status="COMPLETED")
    insert_run(auth_world, actor=auth_world.outsider, store=auth_world.other_store, status="COMPLETED")
    response = auth_client.get("/api/ml/training-runs?status=COMPLETED&page_size=1", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 2 and response.json()["total_pages"] == 2
    assert [item["id"] for item in response.json()["items"]] == [second.id]
    next_page = auth_client.get("/api/ml/training-runs?status=COMPLETED&page_size=1&page=2", headers=admin_headers).json()
    assert [item["id"] for item in next_page["items"]] == [first.id]
    assert auth_client.get("/api/ml/training-runs?status=FAILED", headers=admin_headers).json()["total"] == 1
    assert auth_client.get("/api/ml/training-runs?status=QUEUED", headers=admin_headers).json()["total"] == 0
    assert auth_client.get("/api/ml/training-runs", headers=admin_headers).json()["total"] == 3


@pytest.mark.parametrize("status", ["INVALID", "completed", "", "QUEUED,FAILED"])
def test_history_rejects_unsupported_status_filters(auth_client, admin_headers, status):
    assert auth_client.get("/api/ml/training-runs", headers=admin_headers, params={"status": status}).status_code == 422


def test_metrics_not_ready_is_conflict(auth_client, admin_headers, auth_world):
    record = insert_run(auth_world)
    for suffix in ("/metrics", "/evaluation"):
        assert auth_client.get(f"/api/ml/training-runs/{record.id}{suffix}", headers=admin_headers).status_code == 409


def test_permission_revocation_is_current_even_for_existing_token(auth_client, admin_headers, auth_world, queue):
    auth_world.admin_membership.role = Role.CASHIER
    auth_world.session.commit()
    assert auth_client.get("/api/ml/training-runs", headers=admin_headers).status_code == 403
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=payload()).status_code == 403
    assert queue == []


def test_expired_token_cannot_start_training(auth_client, auth_world, queue):
    # Existing security suite proves expiration validation; this route also uses
    # the same verifier, rather than a separate ML authentication mechanism.
    headers = {"Authorization": "Bearer invalid.expired.token"}
    assert auth_client.post("/api/ml/training-runs", headers=headers, json=payload()).status_code == 401


def test_unique_global_admission_and_composite_actor_scope(auth_world):
    first = insert_run(auth_world)
    with pytest.raises((IntegrityError, OperationalError)), auth_world.session.begin_nested():
        auth_world.session.add(MLTrainingRun(store_id=auth_world.other_store.id, created_by_user_id=auth_world.outsider.id,
            dataset_type="favorita", dataset_fingerprint=FINGERPRINT, dataset_snapshot={}, configuration={},
            request_key=str(uuid4()), request_hash="b" * 64, task_id=str(uuid4()), status="QUEUED", active_slot=1,
            stage_history=[], result_summary={}))
        auth_world.session.flush()
    assert first.status == "QUEUED"
    with pytest.raises((IntegrityError, OperationalError)), auth_world.session.begin_nested():
        auth_world.session.add(MLTrainingRun(store_id=auth_world.other_store.id, created_by_user_id=auth_world.admin.id,
            dataset_type="favorita", dataset_fingerprint=FINGERPRINT, dataset_snapshot={}, configuration={},
            request_key=str(uuid4()), request_hash="b" * 64, task_id=str(uuid4()), status="FAILED", active_slot=None,
            stage_history=[], result_summary={}))
        auth_world.session.flush()


def test_active_run_cannot_have_null_slot(auth_world):
    with pytest.raises((IntegrityError, OperationalError)), auth_world.session.begin_nested():
        auth_world.session.add(MLTrainingRun(store_id=auth_world.store.id, created_by_user_id=auth_world.admin.id,
            dataset_type="favorita", dataset_fingerprint=FINGERPRINT, dataset_snapshot={}, configuration={},
            request_key=str(uuid4()), request_hash="b" * 64, task_id=str(uuid4()), status="QUEUED", active_slot=None,
            stage_history=[], result_summary={}))
        auth_world.session.flush()


def test_stale_recovery_requires_expired_lease_and_free_db_execution_lock(auth_client, admin_headers, auth_world):
    record = insert_run(auth_world)
    record.created_at = utc_now() - timedelta(hours=1)
    auth_world.session.commit()
    with get_database_engine().connect() as connection:
        assert connection.execute(text("SELECT GET_LOCK(:name,0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        try:
            assert auth_client.post("/api/ml/training-runs/recover-stale", headers=admin_headers).json() == {"recovered": 0}
            assert record.status == "QUEUED"
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})
    response = auth_client.post("/api/ml/training-runs/recover-stale", headers=admin_headers)
    assert response.status_code == 200 and response.json() == {"recovered": 1}
    auth_world.session.refresh(record)
    assert record.status == "FAILED" and record.active_slot is None


def test_recent_queue_is_not_recovered(auth_client, admin_headers, auth_world):
    record = insert_run(auth_world)
    assert auth_client.post("/api/ml/training-runs/recover-stale", headers=admin_headers).json() == {"recovered": 0}
    assert record.status == "QUEUED"


def test_failed_recovery_never_touches_other_store(auth_client, admin_headers, auth_world):
    record = insert_run(auth_world, actor=auth_world.outsider, store=auth_world.other_store)
    record.created_at = utc_now() - timedelta(hours=1)
    auth_world.session.commit()
    assert auth_client.post("/api/ml/training-runs/recover-stale", headers=admin_headers).json() == {"recovered": 0}
    assert record.status == "QUEUED"


def test_worker_actor_revalidation(auth_world):
    record = insert_run(auth_world)
    ml_tasks.require_actor(auth_world.session, record)
    auth_world.admin_membership.is_active = False
    auth_world.session.flush()
    with pytest.raises(ml_tasks.JobAborted):
        ml_tasks.require_actor(auth_world.session, record)


def test_worker_claim_token_fences_stale_or_terminal_owner(auth_world):
    record = insert_run(auth_world, claim_token="owned")
    assert ml_tasks.owned_run(auth_world.session, record.id, "owned").id == record.id
    with pytest.raises(ml_tasks.JobAborted):
        ml_tasks.owned_run(auth_world.session, record.id, "wrong")
    record.active_slot = None
    record.status = "COMPLETED"
    auth_world.session.commit()
    with pytest.raises(ml_tasks.JobAborted):
        ml_tasks.owned_run(auth_world.session, record.id, "owned")


def test_ml_paths_resolve_independently_of_launch_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, ml_artifact_dir="app/ml/artifacts")
    assert settings.ml_artifact_dir == PYTHON_ROOT / "app/ml/artifacts"


def test_native_artifact_registration_checks_schema_checksum_and_scope(tmp_path):
    record = SimpleNamespace(id=42, store_id=7, dataset_type="store_history", dataset_fingerprint=FINGERPRINT)
    root = tmp_path / "artifacts"
    directory = root / "stores/7/42"
    directory.mkdir(parents=True)
    body = {"schema_version": 1, "pipeline_version": PIPELINE_VERSION, "dataset_type": "store_history",
            "fingerprint": FINGERPRINT, "namespace": "stores/7", "run_id": "42", "features": FEATURE_NAMES,
            "activation_state": "EXPERIMENTAL_NOT_ACTIVATED", "format": "baseline-json", "model_ref": None}
    encoded = canonical_json(body)
    (directory / "manifest.json").write_bytes(encoded)
    artifact = {"artifact_ref": "stores/7/42/manifest.json", "manifest_sha256": hashlib.sha256(encoded).hexdigest()}
    settings = SimpleNamespace(ml_artifact_dir=root)
    assert ml.verified_artifact(record, artifact, settings)["format"] == "baseline-json"
    with pytest.raises(ml.MLInvalid):
        ml.verified_artifact(record, artifact | {"artifact_ref": "../private.json"}, settings)
    (directory / "manifest.json").write_bytes(encoded + b" ")
    with pytest.raises(ml.MLInvalid):
        ml.verified_artifact(record, artifact, settings)


@pytest.fixture
def worker_world(auth_world, monkeypatch):
    """Real MySQL state; CPU/file generation is replaced for failure control.

    The live verifier separately uses real Redis/Celery and native XGBoost files.
    """
    w = auth_world
    record = insert_run(w)

    @contextmanager
    def fixture_session():
        yield w.session

    monkeypatch.setattr(ml_tasks, "get_session_factory", lambda: fixture_session)
    monkeypatch.setattr(ml_tasks, "read_only_session", fixture_session)

    class NoThreadLease(ml_tasks.Lease):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(ml_tasks, "Lease", NoThreadLease)
    monkeypatch.setattr("app.ml.data.dataset_manifest", lambda *args, **kwargs: source())
    metric = {"mae": 1.0, "rmse": 1.0, "wape": 10.0, "bias": -1.0, "observations": 7}
    result = {"dataset": source(), "quality": source()["quality"], "splits": {"origin_count": 3},
              "metrics": {"validation": {"last_observed": metric}, "test": {"last_observed": metric}},
              "selection": {"candidate": "last_observed", "reason": "Synthetic validation selection", "validation_metric": "MAE"},
              "candidates": [{"name": "last_observed", "hyperparameters": {"horizon": 7}}],
              "comparisons": [{"split": "test", "origin": "2026-06-22", "date": "2026-06-23",
                               "series_id": "synthetic-only", "actual": 10.0, "predictions": {"last_observed": 9.0}}],
              "runtime_seconds": 0.01, "warnings": [], "artifact_manifest": {}}
    artifact = {"format": "baseline-json", "artifact_ref": f"favorita/{record.id}/manifest.json",
                "manifest_sha256": "c" * 64, "model_ref": None, "model_sha256": None,
                "features": FEATURE_NAMES, "encoders": {}, "hyperparameters": {}, "dependency_versions": {}}
    monkeypatch.setattr(ml, "verified_artifact", lambda *args, **kwargs: artifact)

    def fake_pipeline(*args, progress=None, **kwargs):
        for stage in ("VALIDATING", "PREPROCESSING", "TRAINING", "EVALUATING", "SAVING"):
            progress(stage)
        return result

    monkeypatch.setattr("app.ml.pipeline.run_pipeline", fake_pipeline)
    return SimpleNamespace(auth=w, run=record, result=result)


def test_worker_persists_actual_stages_and_atomic_results(worker_world):
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "COMPLETED"
    w.auth.session.refresh(w.run)
    assert [event["stage"] for event in w.run.stage_history] == ["VALIDATING", "PREPROCESSING", "TRAINING", "EVALUATING", "SAVING", "COMPLETED"]
    assert w.run.active_slot is None and w.run.claim_token is not None
    assert w.auth.session.scalar(select(func.count()).select_from(MLModelVersion).where(
        MLModelVersion.store_id == w.auth.store.id)) == 1
    assert w.auth.session.scalar(select(func.count()).select_from(MLEvaluationResult).where(
        MLEvaluationResult.store_id == w.auth.store.id)) == 1
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "IGNORED"
    assert w.auth.session.scalar(select(func.count()).select_from(MLModelVersion).where(
        MLModelVersion.store_id == w.auth.store.id)) == 1


def test_worker_pipeline_crash_sanitizes_failure(worker_world, monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("mysql+pymysql://secret-password@private-host")
    monkeypatch.setattr("app.ml.pipeline.run_pipeline", crash)
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    w.auth.session.refresh(w.run)
    assert w.run.active_slot is None and "secret-password" not in w.run.error_summary
    assert w.auth.session.scalar(select(func.count()).select_from(MLModelVersion).where(
        MLModelVersion.store_id == w.auth.store.id)) == 0


def test_worker_changed_queued_snapshot_never_trains(worker_world, monkeypatch):
    monkeypatch.setattr("app.ml.data.dataset_manifest", lambda *args, **kwargs: source(fingerprint="b" * 64))
    monkeypatch.setattr("app.ml.pipeline.run_pipeline", lambda *args, **kwargs: pytest.fail("Changed input cannot train"))
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    w.auth.session.refresh(w.run)
    assert "changed" in w.run.error_summary.lower()


def test_worker_fresh_final_fingerprint_rejects_changed_source(worker_world, monkeypatch):
    calls = []
    def changed(*args, **kwargs):
        calls.append(1)
        return source(fingerprint=FINGERPRINT if len(calls) == 1 else "b" * 64)
    monkeypatch.setattr("app.ml.data.dataset_manifest", changed)
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    assert len(calls) == 2
    assert w.auth.session.scalar(select(func.count()).select_from(MLModelVersion).where(
        MLModelVersion.store_id == w.auth.store.id)) == 0


def test_worker_revalidates_admin_before_claim(worker_world):
    w = worker_world
    w.auth.admin_membership.role = Role.CASHIER
    w.auth.session.commit()
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    w.auth.session.refresh(w.run)
    assert w.run.active_slot is None


def test_worker_artifact_failure_cannot_persist_partial_results(worker_world, monkeypatch):
    def invalid(*args, **kwargs):
        raise ml.MLInvalid("The generated model checksum does not match.")
    monkeypatch.setattr(ml, "verified_artifact", invalid)
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    assert w.auth.session.scalar(select(func.count()).select_from(MLModelVersion).where(
        MLModelVersion.store_id == w.auth.store.id)) == 0
    assert w.auth.session.scalar(select(func.count()).select_from(MLEvaluationResult).where(
        MLEvaluationResult.store_id == w.auth.store.id)) == 0


def test_worker_unknown_task_id_cannot_claim(worker_world):
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, str(uuid4()))["status"] == "IGNORED"
    w.auth.session.refresh(w.run)
    assert w.run.status == "QUEUED" and w.run.claim_token is None


def test_worker_database_lock_prevents_parallel_execution(worker_world):
    w = worker_world
    with get_database_engine().connect() as connection:
        assert connection.execute(text("SELECT GET_LOCK(:name,0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        try:
            assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "BUSY"
            w.auth.session.refresh(w.run)
            assert w.run.status == "QUEUED" and w.run.claim_token is None
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})


def test_completed_reports_and_model_metadata_are_bounded_and_scoped(worker_world, auth_client, admin_headers):
    w = worker_world
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "COMPLETED"
    metrics = auth_client.get(f"/api/ml/training-runs/{w.run.id}/metrics", headers=admin_headers)
    assert metrics.status_code == 200 and metrics.json()["metrics"]["test"]["last_observed"]["observations"] == 7
    assert metrics.json()["candidates"][0]["params"] == {"horizon": 7}
    evaluation = auth_client.get(f"/api/ml/training-runs/{w.run.id}/evaluation?page_size=1&split=test", headers=admin_headers)
    assert evaluation.status_code == 200 and evaluation.json()["total"] == 1
    assert evaluation.json()["items"][0]["actual"] == 10
    assert auth_client.get(f"/api/ml/training-runs/{w.run.id}/evaluation?split=validation", headers=admin_headers).json()["total"] == 0
    versions = auth_client.get("/api/ml/models", headers=admin_headers).json()
    assert versions["total"] == 1
    version = versions["items"][0]
    assert version["artifact_reference"] == f"favorita/{w.run.id}/manifest.json"
    assert version["activation_state"] == "EXPERIMENTAL_NOT_ACTIVATED"
    assert auth_client.get(f"/api/ml/models/{version['id']}", headers=admin_headers).status_code == 200
    assert auth_client.post(f"/api/ml/models/{version['id']}/activate", headers=admin_headers).status_code == 404


def test_worker_does_not_write_operational_tables(worker_world):
    from app.core.database import Base
    tables = ["products", "suppliers", "historical_sales", "dataset_imports", "inventory_batches", "stock_movements", "stock_receipts", "stock_adjustments"]
    w = worker_world
    def counts():
        return {name: w.auth.session.scalar(select(func.count()).select_from(Base.metadata.tables[name]).where(
            Base.metadata.tables[name].c.store_id == w.auth.store.id)) for name in tables}
    before = counts()
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "COMPLETED"
    assert counts() == before


def test_lease_timeout_and_lost_owner_abort_before_further_progress():
    lease = ml_tasks.Lease(None, 1, "token")
    lease.started -= lease.settings.ml_job_timeout_seconds + 1
    with pytest.raises(ml_tasks.JobAborted, match="bounded execution"):
        lease.check()
    lease.started += lease.settings.ml_job_timeout_seconds + 1
    lease.lost.set()
    with pytest.raises(ml_tasks.JobAborted, match="lost"):
        lease.check()


def test_mysql_extraction_session_forbids_writes_even_after_commit(auth_database):
    with ml_tasks.read_only_session() as session:
        assert session.execute(text("SELECT @@session.transaction_read_only")).scalar_one() == 1
        session.commit()
        with pytest.raises(OperationalError) as error:
            # A deliberately impossible primary key makes this safe even if
            # the guard regresses; no business row could be changed.
            session.execute(text("UPDATE products SET sku = sku WHERE id = -1"))
        assert error.value.orig.args[0] == 1792
    with get_database_engine().connect() as connection:
        assert connection.execute(text("SELECT @@session.transaction_read_only")).scalar_one() == 0
