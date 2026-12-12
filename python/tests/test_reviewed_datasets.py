"""Real-MySQL reviewed assessment, explicit approval and origin admission.

Every native source remains TEST. Positive audit tests explicitly replace only
the in-process pure assessor for a UUID fixture; production refusal is tested
against the same records with that replacement removed.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from reviewed_helpers import (
    PREFIX,
    approval_payload,
    assert_prior_unchanged,
    call,
    install_simulated_eligibility,
    prior_snapshot,
    training_payload,
)
from sqlalchemy import func, select

from app.ml import reviewed_data
from app.models import MLModelVersion, MLTrainingRun, Role
from app.models.data_quality import SalesSource
from app.models.reviewed_datasets import (
    ReviewedDataset,
    ReviewedDatasetBlock,
    ReviewedDatasetEvent,
    ReviewedDatasetProduct,
    ReviewedDatasetSource,
    ReviewedDatasetTrainingLink,
    ReviewedDatasetWriteIntent,
)
from app.services import ml

pytestmark = pytest.mark.integration


def assess(client, world, body=None, expected=201):
    return call(client, world, "POST", "/assess", expected=expected, body=body or world.reviewed_body)


def approve(client, world, dataset, body=None, expected=201):
    return call(client, world, "POST", f"/{dataset['id']}/approve", expected=expected,
                body=body or approval_payload(dataset))


def count(world, model):
    return world.session.scalar(select(func.count()).select_from(model).where(model.store_id == world.auth.store.id))


def test_native_test_history_is_ineligible_even_with_explicit_scope_and_admin_click(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    sent = []
    monkeypatch.setattr(ml, "publish_training_task", lambda *args: sent.append(args))
    before = prior_snapshot(w)
    dataset = assess(auth_client, w)
    assert dataset["status"] == "INELIGIBLE" and not dataset["can_approve"] and not dataset["can_train"]
    assert "SOURCE_NOT_GENUINE" in {problem["code"] for problem in dataset["blockers"]}
    assert all(item["classification"] == "TEST" for item in dataset["sources"])
    approve(auth_client, w, dataset, expected=422)
    response = auth_client.post("/api/ml/training-runs", headers=w.admin_headers, json=training_payload(dataset))
    assert response.status_code in {409, 422} and not sent
    assert count(w, MLTrainingRun) == count(w, MLModelVersion) == count(w, ReviewedDatasetTrainingLink) == 0
    assert_prior_unchanged(w, before)


@pytest.mark.parametrize("classification", ["TEST", "UNVERIFIED"])
def test_source_classification_has_no_client_override_for_production_training(auth_client, reviewed_case, classification):
    w = reviewed_case
    native = w.session.get(SalesSource, w.reviewed_source["id"])
    native.classification = classification
    w.session.commit()
    dataset = assess(auth_client, w)
    assert dataset["status"] == "INELIGIBLE"
    assert "SOURCE_NOT_GENUINE" in {problem["code"] for problem in dataset["blockers"]}


@pytest.mark.parametrize("override", ["allow_test", "store_id", "actor_id", "role", "artifact_path", "training_connected"])
def test_reviewed_requests_cannot_inject_authority_paths_or_test_bypasses(auth_client, reviewed_case, override):
    w = reviewed_case
    body = w.reviewed_body | {override: True if override in {"allow_test", "training_connected"} else "unauthorized"}
    call(auth_client, w, "POST", "/assess", expected=422, body=body)
    assert count(w, ReviewedDataset) == 0


@pytest.mark.parametrize("suffix", ["", "/2147483647", "/2147483647/lineage", "/2147483647/events"])
def test_every_private_dataset_get_requires_current_admin(auth_client, reviewed_world, suffix):
    w = reviewed_world
    assert auth_client.get(PREFIX + suffix).status_code == 401
    assert auth_client.get(PREFIX + suffix, headers=w.cashier_headers).status_code == 403


def test_cashier_cannot_assess_or_approve_despite_valid_body(auth_client, reviewed_case):
    w = reviewed_case
    assert auth_client.post(PREFIX + "/assess", headers=w.cashier_headers, json=w.reviewed_body).status_code == 403
    dataset = assess(auth_client, w)
    assert auth_client.post(PREFIX + f"/{dataset['id']}/approve", headers=w.cashier_headers, json=approval_payload(dataset)).status_code == 403


def test_foreign_dataset_and_lineage_are_indistinguishable_from_missing(auth_client, reviewed_case):
    w = reviewed_case
    dataset = assess(auth_client, w)
    for suffix in ("", "/lineage", "/events"):
        hidden = auth_client.get(PREFIX + f"/{dataset['id']}" + suffix, headers=w.foreign_headers)
        absent = auth_client.get(PREFIX + "/2147483647" + suffix, headers=w.foreign_headers)
        assert hidden.status_code == absent.status_code == 404
        assert hidden.json() == absent.json()
    assert auth_client.post(PREFIX + f"/{dataset['id']}/approve", headers=w.foreign_headers, json=approval_payload(dataset)).status_code == 404


def test_assessment_intent_replays_exact_snapshot_and_changed_body_conflicts(auth_client, reviewed_case):
    w = reviewed_case
    original = assess(auth_client, w)
    replay = assess(auth_client, w, expected=200)
    assert replay == original
    assess(auth_client, w, body=w.reviewed_body | {"reason": "Different explicit synthetic assessment reason"}, expected=409)
    assert count(w, ReviewedDataset) == count(w, ReviewedDatasetEvent) == count(w, ReviewedDatasetWriteIntent) == 1


def test_all_dataset_reads_preserve_all_38_prior_business_and_quality_tables(auth_client, reviewed_case):
    w = reviewed_case
    before = prior_snapshot(w)
    dataset = assess(auth_client, w)
    for suffix in ("", f"/{dataset['id']}", f"/{dataset['id']}/lineage", f"/{dataset['id']}/events"):
        call(auth_client, w, "GET", suffix)
        assert_prior_unchanged(w, before)
    lineage = call(auth_client, w, "GET", f"/{dataset['id']}/lineage", params={"page_size": 1})
    assert lineage["total"] == 35 and len(lineage["items"]) == 1
    assert lineage["items"][0]["quantity"] is not None
    assert dataset["release_support"]["code"] == "REVIEWED_RELEASE_UNSUPPORTED"


def test_positive_audit_boundary_requires_separate_approval_and_never_promotes_native_test_source(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    install_simulated_eligibility(w, monkeypatch)
    before = prior_snapshot(w)
    dataset = assess(auth_client, w)
    assert dataset["status"] == "AWAITING_APPROVAL" and dataset["effective_status"] == "INELIGIBLE"
    assert not dataset["can_approve"] and not dataset["can_train"]  # Native TEST remains visible even in the test-only assembler harness.
    approved = approve(auth_client, w, dataset)
    assert approved["status"] == "APPROVED" and approved["version"] == 2
    assert approved["effective_status"] == "INELIGIBLE" and not approved["can_train"]
    assert [event["action"] for event in approved["events"]] == ["ASSESS", "APPROVE"]
    assert approved["approval"]["reason"] and approved["approval"]["evidence_reference"]
    assert w.session.get(SalesSource, w.reviewed_source["id"]).classification == "TEST"
    assert count(w, MLTrainingRun) == count(w, MLModelVersion) == 0
    assert_prior_unchanged(w, before)


@pytest.mark.parametrize("missing_ack", ["review_acknowledged", "unit_identity_acknowledged"])
def test_each_explicit_approval_acknowledgement_is_mandatory(auth_client, reviewed_case, monkeypatch, missing_ack):
    w = reviewed_case
    install_simulated_eligibility(w, monkeypatch)
    dataset = assess(auth_client, w)
    approve(auth_client, w, dataset, body=approval_payload(dataset, **{missing_ack: False}), expected=422)
    current = call(auth_client, w, "GET", f"/{dataset['id']}")
    assert current["version"] == 1 and current["status"] == "AWAITING_APPROVAL"


def test_approval_same_key_replay_changed_body_and_version_conflicts(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    install_simulated_eligibility(w, monkeypatch)
    dataset = assess(auth_client, w)
    body = approval_payload(dataset)
    original = approve(auth_client, w, dataset, body=body)
    assert approve(auth_client, w, dataset, body=body, expected=200) == original
    approve(auth_client, w, dataset, body=body | {"reason": "Different immutable approval reason"}, expected=409)
    approve(auth_client, w, dataset, body=body | {"idempotency_key": f"p10-{uuid4().hex}"}, expected=409)
    assert count(w, ReviewedDatasetEvent) == 2


def test_approved_test_fixture_is_rejected_when_real_assembler_is_restored(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    with monkeypatch.context() as simulation:
        install_simulated_eligibility(w, simulation)
        dataset = approve(auth_client, w, assess(auth_client, w))
    actual = call(auth_client, w, "GET", f"/{dataset['id']}")
    assert actual["status"] == "APPROVED" and not actual["can_train"]
    assert "SOURCE_NOT_GENUINE" in {problem["code"] for problem in actual["blockers"]}
    sent = []
    monkeypatch.setattr(ml, "publish_training_task", lambda *args: sent.append(args))
    response = auth_client.post("/api/ml/training-runs", headers=w.admin_headers, json=training_payload(dataset))
    assert response.status_code in {409, 422} and not sent
    assert count(w, MLTrainingRun) == count(w, ReviewedDatasetTrainingLink) == 0


@pytest.mark.parametrize("changed", ["sku", "unit", "name", "barcode", "active"])
def test_current_catalog_identity_change_stales_snapshot_without_rewriting_cells(auth_client, reviewed_case, changed):
    w = reviewed_case
    dataset = assess(auth_client, w)
    old = call(auth_client, w, "GET", f"/{dataset['id']}/lineage")["items"]
    if changed == "active":
        w.milk.is_active = False
    else:
        setattr(w.milk, changed, {"sku": "CHANGED-SYNTHETIC", "unit": "kg", "name": "Renamed synthetic milk", "barcode": "0000000000999"}[changed])
    w.session.commit()
    current = call(auth_client, w, "GET", f"/{dataset['id']}")
    assert current["stale"] and "PRODUCT_IDENTITY_CHANGED" in current["stale_reasons"]
    assert call(auth_client, w, "GET", f"/{dataset['id']}/lineage")["items"] == old


@pytest.mark.parametrize("field", ["snapshot", "block_hash", "source_fingerprint", "position"])
def test_changed_stored_block_or_indexed_metadata_is_refused(auth_client, reviewed_case, field):
    w = reviewed_case
    dataset = assess(auth_client, w)
    block = w.session.scalar(select(ReviewedDatasetBlock).where(ReviewedDatasetBlock.dataset_id == dataset["id"]).order_by(ReviewedDatasetBlock.position))
    if field == "snapshot":
        changed = dict(block.snapshot)
        changed["raw_fact_count"] += 1
        block.snapshot = changed
    elif field == "position":
        block.position = 9
    else:
        setattr(block, field, "f" * 64)
    w.session.commit()
    response = auth_client.get(PREFIX + f"/{dataset['id']}", headers=w.admin_headers)
    assert response.status_code == 409 and response.json()["code"] in {"MANIFEST_CORRUPT", "WINDOW_SEAM_INVALID"}


@pytest.mark.parametrize("model,field", [(ReviewedDatasetProduct, "unit"), (ReviewedDatasetSource, "source_version")])
def test_changed_typed_lineage_junction_is_detected(auth_client, reviewed_case, model, field):
    w = reviewed_case
    dataset = assess(auth_client, w)
    record = w.session.scalar(select(model).where(model.dataset_id == dataset["id"]))
    setattr(record, field, "kg" if field == "unit" else 999)
    w.session.commit()
    response = auth_client.get(PREFIX + f"/{dataset['id']}", headers=w.admin_headers)
    assert response.status_code == 409 and response.json()["code"] == "MANIFEST_CORRUPT"


@pytest.mark.parametrize("corruption", ["missing", "content_hash", "manifest_hash", "actor", "count"])
def test_initial_assessment_audit_is_required_and_independently_verified(auth_client, reviewed_case, corruption):
    w = reviewed_case
    dataset = assess(auth_client, w)
    audit = w.session.scalar(select(ReviewedDatasetEvent).where(ReviewedDatasetEvent.dataset_id == dataset["id"]))
    if corruption == "missing":
        w.session.delete(audit)
    elif corruption == "content_hash":
        audit.content_hash = "f" * 64
    elif corruption == "actor":
        audit.actor_user_id = w.auth.cashier.id
    else:
        audit.snapshot = dict(audit.snapshot) | ({"manifest_hash": "f" * 64} if corruption == "manifest_hash" else {"counts": {}})
        audit.content_hash = reviewed_data.digest(audit.snapshot)
    w.session.commit()
    response = auth_client.get(PREFIX + f"/{dataset['id']}", headers=w.admin_headers)
    assert response.status_code == 409 and response.json()["code"] == "MANIFEST_CORRUPT"


@pytest.mark.parametrize("bad_hash", ["f" * 64, "A" * 64, "../secret"])
def test_approval_cannot_select_a_different_or_invalid_manifest(auth_client, reviewed_case, monkeypatch, bad_hash):
    w = reviewed_case
    install_simulated_eligibility(w, monkeypatch)
    dataset = assess(auth_client, w)
    approve(auth_client, w, dataset, body=approval_payload(dataset, manifest_hash=bad_hash), expected=409 if bad_hash == "f" * 64 else 422)


def test_membership_revocation_and_cashier_role_are_current_on_intent_replay(auth_client, reviewed_case, monkeypatch):
    w = reviewed_case
    install_simulated_eligibility(w, monkeypatch)
    dataset = assess(auth_client, w)
    body = approval_payload(dataset)
    approve(auth_client, w, dataset, body=body)
    w.auth.admin_membership.role = Role.CASHIER
    w.session.commit()
    assert auth_client.post(PREFIX + f"/{dataset['id']}/approve", headers=w.admin_headers, json=body).status_code == 403


@pytest.mark.parametrize("offset", [0, 1])
def test_current_or_future_observations_never_enter_production_training(auth_client, reviewed_case, offset):
    w = reviewed_case
    body = w.reviewed_body | {"date_from": w.today.isoformat(), "date_to": (w.today + timedelta(days=offset)).isoformat()}
    dataset = assess(auth_client, w, body=body)
    assert not dataset["can_train"] and dataset["status"] == "INELIGIBLE"
    assert "CURRENT_OR_FUTURE_DAY" in {problem["code"] for problem in dataset["blockers"]}


@pytest.mark.parametrize("horizon", [14, 30])
def test_new_origin_does_not_expand_evaluated_forecast_horizon(auth_client, reviewed_case, horizon):
    w = reviewed_case
    dataset = assess(auth_client, w)
    response = auth_client.post("/api/ml/training-runs", headers=w.admin_headers, json=training_payload(dataset, horizon=horizon))
    assert response.status_code == 422


def test_legacy_dataset_chooser_and_old_phase9_preview_remain_separate(auth_client, reviewed_case):
    w = reviewed_case
    sources = auth_client.get("/api/ml/datasets", headers=w.admin_headers)
    assert sources.status_code == 200
    assert [item["dataset_type"] for item in sources.json()["items"]] == ["favorita", "store_history"]
    assert reviewed_data.ORIGIN == "reviewed_sales"
    assert reviewed_data.RELEASE_SUPPORT["supported"] is False
