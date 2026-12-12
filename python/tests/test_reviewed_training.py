"""New-origin admission and worker fences over real rollback-scoped MySQL.

The only qualifying reader is an explicitly synthetic in-process assembler,
restricted to this UUID store. Native sources stay TEST throughout every case.
"""

from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4

import pytest
from pymysql.err import OperationalError as MySQLError
from reviewed_helpers import (
    approval_payload,
    call,
    install_simulated_eligibility,
    training_payload,
)
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.ml import reviewed_data, reviewed_runtime
from app.ml.data import dataset_manifest
from app.ml.features import FEATURE_NAMES
from app.models import MLEvaluationResult, MLModelVersion, MLTrainingRun, Role
from app.models.reviewed_datasets import (
    ReviewedDatasetEvent,
    ReviewedDatasetTrainingLink,
    ReviewedDatasetWriteIntent,
)
from app.services import ml, reviewed_datasets
from app.workers import ml_tasks

pytestmark = pytest.mark.integration


@pytest.fixture
def approved_case(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    w.real_assembler = install_simulated_eligibility(w, monkeypatch)
    assessed = call(auth_client, w, "POST", "/assess", expected=201, body=w.reviewed_body)
    w.approved = call(auth_client, w, "POST", f"/{assessed['id']}/approve", expected=201, body=approval_payload(assessed))
    w.training_body = training_payload(w.approved)
    w.sent = []
    monkeypatch.setattr(ml, "publish_training_task", lambda *args: w.sent.append(args))
    return w


def submit(client, w, body=None, *, expected=202):
    response = client.post("/api/ml/training-runs", headers=w.admin_headers, json=body or w.training_body)
    assert response.status_code == expected, response.text
    return response.json()


def rows(w, model):
    return list(w.session.scalars(select(model).where(model.store_id == w.auth.store.id)))


def test_new_origin_requires_explicit_approved_id_and_separate_submission(auth_client, approved_case):
    w = approved_case
    assert not rows(w, MLTrainingRun) and not w.sent
    missing = dict(w.training_body)
    missing.pop("reviewed_dataset_id")
    submit(auth_client, w, missing, expected=422)
    created = submit(auth_client, w)
    run = rows(w, MLTrainingRun)[0]
    link = rows(w, ReviewedDatasetTrainingLink)[0]
    assert created["status"] == "QUEUED" and created["dataset_type"] == "reviewed_sales"
    assert run.dataset_snapshot["provenance"]["reviewed_dataset_id"] == w.approved["id"]
    assert run.dataset_snapshot["provenance"]["reviewed_manifest_hash"] == w.approved["manifest_hash"]
    assert link.approved_version == 2 and link.training_run_id == run.id
    assert [event.action for event in rows(w, ReviewedDatasetEvent)] == ["ASSESS", "APPROVE", "TRAIN_SUBMIT"]
    assert len(w.sent) == 1 and not rows(w, MLModelVersion)


def test_submission_replays_frozen_original_response_after_run_status_changes(auth_client, approved_case):
    w = approved_case
    initial = submit(auth_client, w)
    run = rows(w, MLTrainingRun)[0]
    run.status, run.active_slot = "FAILED", None
    w.session.commit()
    replay = submit(auth_client, w, expected=200)
    assert replay == initial and replay["status"] == "QUEUED"
    assert len(w.sent) == len(rows(w, MLTrainingRun)) == len(rows(w, ReviewedDatasetTrainingLink)) == 1
    submit(auth_client, w, w.training_body | {"preset": "safe"}, expected=422)
    submit(auth_client, w, w.training_body | {"data_fingerprint": "f" * 64}, expected=409)


def test_submission_cannot_auto_select_a_different_or_latest_dataset(auth_client, approved_case):
    w = approved_case
    submit(auth_client, w, w.training_body | {"reviewed_dataset_id": 2147483647}, expected=404)
    submit(auth_client, w, w.training_body | {"data_fingerprint": "f" * 64}, expected=409)
    assert not rows(w, MLTrainingRun) and not w.sent


def test_training_intent_is_authorized_again_before_replay(auth_client, approved_case):
    w = approved_case
    submit(auth_client, w)
    w.auth.admin_membership.is_active = False
    w.session.commit()
    submit(auth_client, w, expected=401)
    assert len(w.sent) == len(rows(w, MLTrainingRun)) == 1


def test_cpu_busy_blocks_second_intent_without_partial_dataset_audit(auth_client, approved_case):
    w = approved_case
    submit(auth_client, w)
    before = len(rows(w, ReviewedDatasetEvent)), len(rows(w, ReviewedDatasetWriteIntent))
    submit(auth_client, w, w.training_body | {"request_key": f"new-{uuid4().hex}"}, expected=409)
    assert before == (len(rows(w, ReviewedDatasetEvent)), len(rows(w, ReviewedDatasetWriteIntent)))
    assert len(rows(w, ReviewedDatasetTrainingLink)) == len(w.sent) == 1


def test_uncertain_broker_publish_is_durable_and_same_intent_never_redispatches(auth_client, approved_case, monkeypatch):
    w = approved_case
    def uncertain(*args):
        w.sent.append(args)
        raise RuntimeError("redis://private-host:secret-do-not-leak")
    monkeypatch.setattr(ml, "publish_training_task", uncertain)
    result = submit(auth_client, w, expected=503)
    assert "secret-do-not-leak" not in str(result)
    run = rows(w, MLTrainingRun)[0]
    assert run.status == "FAILED" and run.active_slot is None
    assert len(rows(w, ReviewedDatasetTrainingLink)) == 1
    replay = submit(auth_client, w, expected=200)
    assert replay["id"] == run.id and replay["status"] == "QUEUED" and len(w.sent) == 1


@pytest.mark.parametrize("code", [1205, 1213])
def test_submission_retries_whole_atomic_transaction_after_partial_audit(auth_client, approved_case, monkeypatch, code):
    w = approved_case
    real = reviewed_datasets.save_training_intent
    attempts = []
    def interrupted(*args):
        attempts.append(1)
        real(*args)
        if len(attempts) == 1:
            raise OperationalError("synthetic admission retry", {}, MySQLError(code, "Explicit test contention"))
    monkeypatch.setattr(reviewed_datasets, "save_training_intent", interrupted)
    submit(auth_client, w)
    assert len(attempts) == 2 and len(w.sent) == 1
    assert len(rows(w, MLTrainingRun)) == len(rows(w, ReviewedDatasetTrainingLink)) == 1
    assert [event.action for event in rows(w, ReviewedDatasetEvent)].count("TRAIN_SUBMIT") == 1


@pytest.mark.parametrize("code", [1205, 1213])
def test_submission_retry_limit_rolls_back_every_partial_run_and_link(auth_client, approved_case, monkeypatch, code):
    w = approved_case
    attempts = []
    def interrupted(*args):
        attempts.append(1)
        raise OperationalError("synthetic bounded retry", {}, MySQLError(code, "Explicit test contention"))
    monkeypatch.setattr(reviewed_datasets, "save_training_intent", interrupted)
    submit(auth_client, w, expected=503)
    assert len(attempts) == 3 and not w.sent
    assert not rows(w, MLTrainingRun) and not rows(w, ReviewedDatasetTrainingLink)
    assert [event.action for event in rows(w, ReviewedDatasetEvent)] == ["ASSESS", "APPROVE"]


@pytest.fixture
def reviewed_worker(auth_client, approved_case, monkeypatch):
    """Real SQL execution fences and stages; controlled CPU/export seam only."""
    w = approved_case
    created = submit(auth_client, w)
    w.run = w.session.get(MLTrainingRun, created["id"])

    @contextmanager
    def fixture_session():
        yield w.session

    monkeypatch.setattr(ml_tasks, "get_session_factory", lambda: fixture_session)
    monkeypatch.setattr(ml_tasks, "read_only_session", fixture_session)
    monkeypatch.setattr(reviewed_runtime, "get_session_factory", lambda: fixture_session)
    class NoThreadLease(ml_tasks.Lease):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return None
    monkeypatch.setattr(ml_tasks, "Lease", NoThreadLease)
    w.pipeline_calls = []
    def controlled_pipeline(dataset_type, store_id, *, reviewed_dataset_id, publication_guard, progress, **kwargs):
        assert dataset_type == "reviewed_sales" and store_id == w.auth.store.id
        assert reviewed_dataset_id == w.approved["id"] and callable(publication_guard)
        w.pipeline_calls.append(reviewed_dataset_id)
        for stage in ("PREPROCESSING", "TRAINING", "EVALUATING", "SAVING"):
            progress(stage)
        with publication_guard():
            current = dataset_manifest(dataset_type, store_id, session=w.session, reviewed_dataset_id=reviewed_dataset_id)
        metric = {"mae": 1., "rmse": 1., "wape": 10., "bias": -1., "observations": 7}
        return {"dataset": current, "quality": current["quality"], "splits": {"origin_count": 3},
                "metrics": {"validation": {"last_observed": metric}, "test": {"last_observed": metric}},
                "selection": {"candidate": "last_observed", "reason": "Explicit SYNTHETIC worker seam", "validation_metric": "MAE"},
                "candidates": [{"name": "last_observed", "hyperparameters": {"horizon": 7}}],
                "comparisons": [], "runtime_seconds": .01, "warnings": ["SYNTHETIC worker seam only"], "artifact_manifest": {}}
    w.controlled_pipeline = controlled_pipeline
    monkeypatch.setattr("app.ml.pipeline.run_pipeline", controlled_pipeline)
    artifact = {"format": "baseline-json", "artifact_ref": f"stores/{w.auth.store.id}/{w.run.id}/manifest.json",
                "manifest_sha256": "c" * 64, "model_ref": None, "model_sha256": None,
                "features": FEATURE_NAMES, "encoders": {}, "hyperparameters": {}, "dependency_versions": {}}
    monkeypatch.setattr(ml, "verified_artifact", lambda *args, **kwargs: artifact)
    return w


def test_worker_pins_dataset_and_approval_and_deduplicates_delivery(reviewed_worker):
    w = reviewed_worker
    result = ml_tasks.execute_training(w.run.id, w.run.task_id)
    assert result["status"] == "COMPLETED"
    assert w.pipeline_calls == [w.approved["id"]]
    model = rows(w, MLModelVersion)[0]
    assert model.dataset_type == "reviewed_sales" and model.activation_state == "EXPERIMENTAL_NOT_ACTIVATED"
    assert len(rows(w, MLEvaluationResult)) == 1
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "IGNORED"
    assert len(rows(w, MLModelVersion)) == 1


@pytest.mark.parametrize("change", ["membership", "test_source", "catalog", "link", "pinned_id", "approval_hash"])
def test_worker_rechecks_every_queued_provenance_before_fitting(reviewed_worker, monkeypatch, change):
    w = reviewed_worker
    if change == "membership":
        w.auth.admin_membership.role = Role.CASHIER
    elif change == "test_source":
        monkeypatch.setattr(reviewed_data, "assemble_reviewed", w.real_assembler)
    elif change == "catalog":
        w.milk.unit = "kg"
    elif change == "link":
        w.session.delete(rows(w, ReviewedDatasetTrainingLink)[0])
    elif change == "approval_hash":
        approved_event = next(event for event in rows(w, ReviewedDatasetEvent) if event.action == "APPROVE")
        approved_event.content_hash = "e" * 64
    else:
        snapshot = deepcopy(w.run.dataset_snapshot)
        snapshot["provenance"]["reviewed_dataset_id"] += 100000
        w.run.dataset_snapshot = snapshot
    w.session.commit()
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    assert not w.pipeline_calls and not rows(w, MLModelVersion) and not rows(w, MLEvaluationResult)


@pytest.mark.parametrize("change", ["catalog", "membership", "result_provenance", "artifact"])
def test_worker_running_changes_or_corrupt_export_never_register_partial_model(reviewed_worker, monkeypatch, change):
    w = reviewed_worker
    real = w.controlled_pipeline
    def during_fit(*args, **kwargs):
        result = real(*args, **kwargs)
        if change == "catalog":
            w.milk.unit = "kg"
            w.session.commit()
        elif change == "membership":
            w.auth.admin_membership.role = Role.CASHIER
            w.session.commit()
        elif change == "result_provenance":
            result["dataset"]["provenance"]["reviewed_dataset_id"] += 100000
        return result
    monkeypatch.setattr("app.ml.pipeline.run_pipeline", during_fit)
    if change == "artifact":
        def corrupt(*args, **kwargs):
            raise ml.MLInvalid("The reviewed artifact checksum does not match.")
        monkeypatch.setattr(ml, "verified_artifact", corrupt)
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "FAILED"
    assert len(w.pipeline_calls) == 1 and not rows(w, MLModelVersion) and not rows(w, MLEvaluationResult)


def test_reviewed_release_remains_explicitly_unsupported_after_evaluation(auth_client, reviewed_worker):
    w = reviewed_worker
    assert ml_tasks.execute_training(w.run.id, w.run.task_id)["status"] == "COMPLETED"
    model = rows(w, MLModelVersion)[0]
    response = auth_client.get(f"/api/ml/models/{model.id}", headers=w.admin_headers)
    assert response.status_code == 200
    assert response.json()["release_support"]["code"] == "REVIEWED_RELEASE_UNSUPPORTED"
    assert model.activation_state == "EXPERIMENTAL_NOT_ACTIVATED"
