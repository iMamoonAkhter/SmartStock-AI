"""Store-isolated MySQL HTTP contracts and immutable serving decisions."""

from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import (
    Category,
    InventoryBatch,
    MLForecastPoint,
    MLForecastRun,
    MLModelActivationEvent,
    MLModelRelease,
    MLModelVersion,
    MLReorderAssessment,
    MLTrainingRun,
    Product,
)
from app.models.common import utc_now
from app.services import inventory, ml, serving
from app.services.auth import AuthContext
from app.workers import release_tasks

pytestmark = pytest.mark.integration
FP = "a" * 64
GETS = ["/api/ml/models/active", "/api/ml/releases", "/api/ml/releases/987654321", "/api/forecasts/eligibility",
        "/api/forecasts", "/api/forecasts/987654321", "/api/forecasts/987654321/points",
        "/api/reorder/assessments", "/api/reorder/assessments/987654321"]
POSTS = ["/api/ml/models/987654321/release", "/api/ml/releases/987654321/activate",
         "/api/ml/releases/987654321/deactivate", "/api/forecasts/generate", "/api/reorder/assessments"]


@pytest.mark.parametrize("path", GETS)
def test_serving_reads_require_login(auth_client, path):
    assert auth_client.get(path).status_code == 401


@pytest.mark.parametrize("path", GETS)
def test_serving_reads_forbid_cashier(auth_client, cashier_headers, path):
    assert auth_client.get(path, headers=cashier_headers).status_code == 403


@pytest.mark.parametrize("path", POSTS)
def test_serving_writes_require_login(auth_client, path):
    assert auth_client.post(path, json={}).status_code == 401


@pytest.mark.parametrize("path", POSTS)
def test_serving_writes_forbid_cashier(auth_client, cashier_headers, path):
    assert auth_client.post(path, headers=cashier_headers, json={}).status_code == 403


def test_actual_empty_store_is_honestly_ineligible(auth_client, admin_headers):
    response = auth_client.get("/api/forecasts/eligibility", headers=admin_headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["status"] == "INELIGIBLE" and not data["can_generate"]
    assert data["active_release"] is None and data["last_observed_date"] is None
    assert data["products"] == [] and data["supported_horizons"] == [7]
    assert data["attestation_required"] is True
    assert data["import_url"] == "/app/imports/sales"


def test_active_literal_route_does_not_collide_with_phase6_id(auth_client, admin_headers):
    assert auth_client.get("/api/ml/models/active", headers=admin_headers).json() == {"active_release": None}


@pytest.mark.parametrize("path", ["/api/ml/releases", "/api/forecasts", "/api/reorder/assessments"])
def test_empty_history_is_real_pagination(auth_client, admin_headers, path):
    assert auth_client.get(path, headers=admin_headers).json() == {"items": [], "page": 1, "page_size": 20, "total": 0, "total_pages": 0}


@pytest.mark.parametrize("path", ["/api/ml/releases/987654321", "/api/forecasts/987654321", "/api/forecasts/987654321/points", "/api/reorder/assessments/987654321"])
def test_missing_objects_are_404(auth_client, admin_headers, path):
    assert auth_client.get(path, headers=admin_headers).status_code == 404


@pytest.fixture
def serving_world(auth_world):
    w, s = auth_world, auth_world.session
    category = Category(store_id=w.store.id, name="Synthetic serving fixture category")
    s.add(category)
    s.flush()
    product = Product(store_id=w.store.id, category_id=category.id, name="Synthetic fractional product", sku=f"P7-{w.suffix}",
        purchase_price=Decimal("1.00"), selling_price=Decimal("2.00"), unit="kg", minimum_stock=Decimal("0.500"))
    s.add(product)
    run = MLTrainingRun(store_id=w.store.id, created_by_user_id=w.admin.id, dataset_type="store_history", dataset_fingerprint=FP,
        dataset_snapshot={}, configuration={}, request_key=str(uuid4()), request_hash=FP, task_id=str(uuid4()), status="COMPLETED",
        active_slot=None, selected_candidate="seasonal_naive", stage_history=[], result_summary={})
    s.add(run)
    s.flush()
    version = MLModelVersion(store_id=w.store.id, training_run_id=run.id, dataset_type="store_history", granularity="Synthetic product test",
        format="baseline-json", artifact_reference=f"stores/{w.store.id}/{run.id}/manifest.json", artifact_checksum=FP,
        features=[], encoders={}, hyperparameters={}, dependency_versions={}, metrics={}, selected_candidate="seasonal_naive", runtime_seconds=1)
    s.add(version)
    s.flush()
    admin = AuthContext(w.admin, w.store, w.admin_membership)
    cutoff = inventory.local_date(w.store) - timedelta(days=1)
    row = MLModelRelease(store_id=w.store.id, created_by_user_id=w.admin.id, source_version_id=version.id, source_run_id=run.id,
        selected_candidate=version.selected_candidate, training_cutoff=cutoff, as_of=utc_now(), dataset_fingerprint=FP,
        catalog_fingerprint="b" * 64, request_key=str(uuid4()), request_hash=FP, task_id=str(uuid4()), status="READY", active_slot=None,
        qa={}, policy={}, stage_history=[], artifact_reference=f"stores/{w.store.id}/releases/test/manifest.json", artifact_checksum=FP)
    s.add(row)
    s.commit()
    return SimpleNamespace(w=w, session=s, admin=admin, category=category, product=product, run=run, version=version, release=row, cutoff=cutoff)


@pytest.fixture
def serving_ready(serving_world, monkeypatch):
    t = serving_world
    monkeypatch.setattr(serving, "_release_stale", lambda *args, **kwargs: False)
    monkeypatch.setattr(serving, "_verify_release", lambda *args, **kwargs: (None, {}))
    source = SimpleNamespace(fingerprint=FP)
    monkeypatch.setattr(serving, "_validate_source", lambda *args, **kwargs: (source, [t.product], "b" * 64, {"passed": True}))
    predictions = [{"product_id": t.product.id, "series_id": f"product:{t.product.id}", "date": (t.cutoff + timedelta(days=i)).isoformat(),
                    "predicted_quantity": "1.125"} for i in range(1, 8)]
    monkeypatch.setattr("app.ml.serving.forecast_release", lambda *args, **kwargs: predictions)
    return t


def activation(**changes):
    return {"request_key": str(uuid4()), "reason": "Reviewed synthetic evaluation and bias", "review_acknowledged": True} | changes


def generation(t, **changes):
    return {"request_key": str(uuid4()), "release_id": t.release.id, "as_of": utc_now().replace(tzinfo=UTC).isoformat(),
            "fully_observed_through": t.cutoff.isoformat(), "horizon": 7, "data_fingerprint": FP} | changes


def activate_and_generate(t, client, headers):
    assert client.post(f"/api/ml/releases/{t.release.id}/activate", headers=headers, json=activation()).status_code == 200
    body = generation(t)
    response = client.post("/api/forecasts/generate", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json(), body


def test_release_activation_requires_explicit_review(serving_ready, auth_client, admin_headers):
    t = serving_ready
    response = auth_client.post(f"/api/ml/releases/{t.release.id}/activate", headers=admin_headers, json=activation(review_acknowledged=False))
    assert response.status_code == 422
    assert t.session.get(MLModelRelease, t.release.id).status == "READY"


def test_stale_release_activation_is_refused(serving_ready, auth_client, admin_headers, monkeypatch):
    monkeypatch.setattr(serving, "_release_stale", lambda *args, **kwargs: True)
    assert auth_client.post(f"/api/ml/releases/{serving_ready.release.id}/activate", headers=admin_headers, json=activation()).status_code == 409


def test_tampered_release_activation_is_safe(serving_ready, auth_client, admin_headers, monkeypatch):
    def invalid(*args):
        raise ml.MLInvalid("The deployment artifact failed verification.")
    monkeypatch.setattr(serving, "_verify_release", invalid)
    response = auth_client.post(f"/api/ml/releases/{serving_ready.release.id}/activate", headers=admin_headers, json=activation())
    assert response.status_code == 422 and "Traceback" not in response.text


def test_activation_and_deactivation_audited_idempotent(serving_ready, auth_client, admin_headers):
    t = serving_ready
    payload = activation()
    path = f"/api/ml/releases/{t.release.id}/activate"
    first = auth_client.post(path, headers=admin_headers, json=payload)
    assert first.status_code == 200 and first.json()["status"] == "ACTIVE"
    assert auth_client.post(path, headers=admin_headers, json=payload).json() == first.json()
    assert t.session.scalar(select(func.count()).select_from(MLModelActivationEvent).where(MLModelActivationEvent.store_id == t.w.store.id)) == 1
    assert auth_client.post(path, headers=admin_headers, json=payload | {"reason": "Changed intended review reason"}).status_code == 409
    deact = auth_client.post(path.replace("activate", "deactivate"), headers=admin_headers, json=activation())
    assert deact.status_code == 200 and deact.json()["status"] == "INACTIVE"
    # Earlier intent remains reproducible even after later activation state changes.
    assert auth_client.post(path, headers=admin_headers, json=payload).json() == first.json()


def test_forecast_requires_active_release(serving_ready, auth_client, admin_headers):
    response = auth_client.post("/api/forecasts/generate", headers=admin_headers, json=generation(serving_ready))
    assert response.status_code == 409


@pytest.mark.parametrize("horizon", [1, 14, 30, True])
def test_unsupported_horizons_are_422(serving_ready, auth_client, admin_headers, horizon):
    assert auth_client.post("/api/forecasts/generate", headers=admin_headers, json=generation(serving_ready, horizon=horizon)).status_code == 422


@pytest.mark.parametrize("extra", [{"store_id": 123}, {"model_path": "../../private"}])
def test_arbitrary_store_and_path_are_not_accepted(serving_ready, auth_client, admin_headers, extra):
    assert auth_client.post("/api/forecasts/generate", headers=admin_headers, json=generation(serving_ready) | extra).status_code == 422


def test_forecast_exact_seven_dates_decimal_replay(serving_ready, auth_client, admin_headers):
    t = serving_ready
    result, payload = activate_and_generate(t, auth_client, admin_headers)
    assert result["products"][0]["predicted_quantity"] == "7.875"
    assert result["products"][0]["unit"] == "kg"
    replay = auth_client.post("/api/forecasts/generate", headers=admin_headers, json=payload)
    assert replay.status_code == 200 and replay.json() == result
    assert auth_client.get(f"/api/forecasts/{result['id']}", headers=admin_headers).json() == result
    points = auth_client.get(f"/api/forecasts/{result['id']}/points", headers=admin_headers).json()
    assert points["total"] == 7
    assert [p["forecast_date"] for p in points["items"]] == [(t.cutoff + timedelta(days=i)).isoformat() for i in range(1, 8)]
    assert {p["predicted_quantity"] for p in points["items"]} == {"1.125"}
    assert t.session.scalar(select(func.count()).select_from(MLForecastRun).where(MLForecastRun.store_id == t.w.store.id)) == 1
    assert auth_client.post("/api/forecasts/generate", headers=admin_headers, json=payload | {"as_of": utc_now().replace(tzinfo=UTC).isoformat()}).status_code == 409


def test_foreign_forecast_and_release_are_404(serving_ready, auth_client, admin_headers):
    from app.core.security import issue_access_token
    t = serving_ready
    result, _ = activate_and_generate(t, auth_client, admin_headers)
    foreign = {"Authorization": f"Bearer {issue_access_token(t.w.outsider.id, t.w.other_store.id).token}"}
    for path in (f"/api/ml/releases/{t.release.id}", f"/api/forecasts/{result['id']}", f"/api/forecasts/{result['id']}/points"):
        assert auth_client.get(path, headers=foreign).status_code == 404
    assert auth_client.post(f"/api/ml/releases/{t.release.id}/activate", headers=foreign, json=activation()).status_code == 404
    assert auth_client.get("/api/forecasts", headers=foreign).json()["total"] == 0


def test_public_candidate_cannot_release(serving_world, auth_client, admin_headers):
    t = serving_world
    t.version.dataset_type = t.run.dataset_type = "favorita"
    t.session.commit()
    body = generation(t)
    body.pop("release_id")
    body["review_acknowledged"] = True
    response = auth_client.post(f"/api/ml/models/{t.version.id}/release", headers=admin_headers, json=body)
    assert response.status_code == 422 and "Public" in response.json()["detail"]
    assert t.version.activation_state == "EXPERIMENTAL_NOT_ACTIVATED"


@pytest.mark.parametrize("field,value", [("unit_step", "0"), ("unit_step", "nan"), ("unit_step", "Infinity"),
    ("unit_step", "banana"), ("unit_step", "0.0001"), ("unit_step", 1.25), ("safety_stock", "-1")])
def test_reorder_quantity_input_validation(auth_client, admin_headers, field, value):
    body = {"request_key": str(uuid4()), "forecast_id": 1, "product_id": 1, field: value}
    assert auth_client.post("/api/reorder/assessments", headers=admin_headers, json=body).status_code == 422


def stock(initialized=True):
    return {"product_id": 1, "inventory_initialized": initialized, "on_hand_stock": "2.000", "sellable_stock": "2.000",
            "expired_stock": "0.000", "status": "IN_STOCK" if initialized else "NOT_INITIALIZED"}


def assessment(t, forecast, **changes):
    return {"request_key": str(uuid4()), "forecast_id": forecast["id"], "product_id": t.product.id,
        "lead_time_days": 1, "review_period_days": 6, "safety_stock": "0.500", "unit_step": "0.250",
        "full_day_planning_acknowledged": True} | changes


def test_reorder_missing_inputs_returns_null_snapshot(serving_ready, auth_client, admin_headers, monkeypatch):
    t = serving_ready
    forecast, _ = activate_and_generate(t, auth_client, admin_headers)
    monkeypatch.setattr(serving, "_stock_snapshot", lambda *args: stock())
    body = assessment(t, forecast, lead_time_days=None, unit_step=None, full_day_planning_acknowledged=False)
    response = auth_client.post("/api/reorder/assessments", headers=admin_headers, json=body)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "INSUFFICIENT_INPUTS" and result["suggested_quantity"] is None
    assert "MISSING_LEAD_TIME_DAYS" in result["reasons"]
    assert auth_client.post("/api/reorder/assessments", headers=admin_headers, json=body).json() == result
    assert auth_client.get(f"/api/reorder/assessments/{result['id']}", headers=admin_headers).json() == result


def test_uninitialized_stock_has_no_recommendation(serving_ready, auth_client, admin_headers, monkeypatch):
    t = serving_ready
    forecast, _ = activate_and_generate(t, auth_client, admin_headers)
    monkeypatch.setattr(serving, "_stock_snapshot", lambda *args: stock(False))
    result = auth_client.post("/api/reorder/assessments", headers=admin_headers, json=assessment(t, forecast)).json()
    assert result["status"] == "UNINITIALIZED_STOCK" and result["suggested_quantity"] is None


def test_reorder_full_window_over_seven_refused(serving_ready, auth_client, admin_headers, monkeypatch):
    t = serving_ready
    forecast, _ = activate_and_generate(t, auth_client, admin_headers)
    monkeypatch.setattr(serving, "_stock_snapshot", lambda *args: stock())
    assert auth_client.post("/api/reorder/assessments", headers=admin_headers, json=assessment(t, forecast, lead_time_days=7)).status_code == 422


def test_reorder_reads_existing_stock_and_never_writes_balance(serving_ready, auth_client, admin_headers, monkeypatch):
    t = serving_ready
    forecast, _ = activate_and_generate(t, auth_client, admin_headers)
    batch = InventoryBatch(store_id=t.w.store.id, product_id=t.product.id, batch_number="SYNTHETIC-P7-ONLY", received_quantity=Decimal("2.000"),
        remaining_quantity=Decimal("2.000"), expiry_date=t.cutoff + timedelta(days=1))
    t.session.add(batch)
    t.session.commit()
    monkeypatch.setattr(serving, "_stock_snapshot", lambda *args: stock())
    result = auth_client.post("/api/reorder/assessments", headers=admin_headers, json=assessment(t, forecast)).json()
    assert result["status"] == "PROVISIONAL_MANUAL_REVIEW"
    assert result["projected_expiry_loss"] == "0.875"
    assert result["forecast_quantity"] == "7.875" and result["coverage_gap"] == "7.250" and result["suggested_quantity"] == "7.250"
    assert t.session.get(InventoryBatch, batch.id).remaining_quantity == Decimal("2.000")
    assert t.session.get(Product, t.product.id).selling_price == Decimal("2.00")
    assert t.session.scalar(select(func.count()).select_from(MLForecastPoint).where(MLForecastPoint.store_id == t.w.store.id)) == 7
    assert t.session.scalar(select(func.count()).select_from(MLReorderAssessment).where(MLReorderAssessment.store_id == t.w.store.id)) == 1


@pytest.mark.parametrize("age", [-1, 0, 2, 100])
def test_full_day_cutoff_boundary_rejects_future_partial_stale(auth_world, age):
    today = inventory.local_date(auth_world.store)
    with pytest.raises(ml.MLInvalid):
        serving._as_of(auth_world.store, utc_now().replace(tzinfo=UTC), today - timedelta(days=age))


@pytest.mark.parametrize("seconds", [1, 60, 300])
def test_future_as_of_is_strictly_rejected_before_midnight(seconds, monkeypatch):
    now = datetime(2026, 11, 2, 18, 59, 30)
    monkeypatch.setattr(serving, "utc_now", lambda: now)
    store = SimpleNamespace(timezone="Asia/Karachi")
    instant = (now + timedelta(seconds=seconds)).replace(tzinfo=UTC)
    with pytest.raises(ml.MLInvalid):
        serving._as_of(store, instant, instant.astimezone(inventory.store_zone(store)).date() - timedelta(days=1))


def test_store_local_boundary_changes_fully_observed_day(monkeypatch):
    now = datetime(2026, 11, 2, 19, 0, 0)
    monkeypatch.setattr(serving, "utc_now", lambda: now)
    store = SimpleNamespace(timezone="Asia/Karachi")
    instant = now.replace(tzinfo=UTC)
    assert serving._as_of(store, instant, datetime(2026, 11, 2).date()).isoformat() == "2026-11-03"
    with pytest.raises(ml.MLInvalid):
        serving._as_of(store, instant, datetime(2026, 11, 3).date())


def test_operational_past_window_refused_even_with_wider_config(monkeypatch):
    now = datetime(2026, 11, 3, 8, 0, 0)
    monkeypatch.setattr(serving, "utc_now", lambda: now)
    monkeypatch.setattr(serving, "get_settings", lambda: SimpleNamespace(ml_release_max_source_age_days=7))
    store = SimpleNamespace(timezone="Asia/Karachi")
    with pytest.raises(ml.MLInvalid):
        serving._as_of(store, now.replace(tzinfo=UTC), now.date() - timedelta(days=3))


@pytest.fixture
def release_queue(serving_world, monkeypatch):
    t, sent = serving_world, []
    source = SimpleNamespace(fingerprint=FP)
    monkeypatch.setattr(serving, "_evaluated", lambda *args, **kwargs: (t.version, t.run, {}, {}))
    monkeypatch.setattr(serving, "_validate_source", lambda *args, **kwargs: (source, [t.product], "b" * 64, {"passed": True}))
    monkeypatch.setattr(serving, "_release_stale", lambda *args, **kwargs: False)
    monkeypatch.setattr("app.ml.serving.review_evaluation", lambda *args, **kwargs: {"passed": True})
    monkeypatch.setattr(serving, "publish_release_task", lambda *args: sent.append(args))
    return t, sent


def release_payload(t, **changes):
    body = generation(t)
    body.pop("release_id")
    return body | {"review_acknowledged": True} | changes


def test_release_queue_is_real_durable_intent_and_replay(release_queue, auth_client, admin_headers):
    t, sent = release_queue
    body = release_payload(t)
    path = f"/api/ml/models/{t.version.id}/release"
    first = auth_client.post(path, headers=admin_headers, json=body)
    assert first.status_code == 202, first.text
    assert first.json()["status"] == "QUEUED" and first.json()["can_activate"] is False
    assert len(sent) == 1 and sent[0][0] == first.json()["id"]
    repeat = auth_client.post(path, headers=admin_headers, json=body)
    assert repeat.status_code == 200 and repeat.json() == first.json() and len(sent) == 1
    assert auth_client.post(path, headers=admin_headers, json=body | {"review_acknowledged": False}).status_code == 409


def test_release_review_ack_is_required(release_queue, auth_client, admin_headers):
    t, sent = release_queue
    assert auth_client.post(f"/api/ml/models/{t.version.id}/release", headers=admin_headers,
        json=release_payload(t, review_acknowledged=False)).status_code == 422
    assert sent == []


def test_release_publish_failure_has_safe_durable_failure(release_queue, auth_client, admin_headers, monkeypatch):
    t, _ = release_queue
    def unavailable(*args):
        raise RuntimeError("redis://secret@private.invalid")
    monkeypatch.setattr(serving, "publish_release_task", unavailable)
    response = auth_client.post(f"/api/ml/models/{t.version.id}/release", headers=admin_headers, json=release_payload(t))
    assert response.status_code == 503 and "secret" not in response.text and "private" not in response.text
    last = t.session.scalar(select(MLModelRelease).where(MLModelRelease.store_id == t.w.store.id).order_by(MLModelRelease.id.desc()))
    assert last.status == "FAILED" and last.active_slot is None


def test_training_slot_blocks_release_admission(release_queue, auth_client, admin_headers):
    t, sent = release_queue
    t.run.status, t.run.active_slot = "QUEUED", 1
    t.session.commit()
    response = auth_client.post(f"/api/ml/models/{t.version.id}/release", headers=admin_headers, json=release_payload(t))
    assert response.status_code == 409 and sent == []


def test_release_slot_blocks_phase6_training_admission(serving_world, auth_client, admin_headers):
    t = serving_world
    t.release.status, t.release.active_slot = "QUEUED", 1
    t.session.commit()
    body = {"dataset_type": "store_history", "horizon": 7, "preset": "development", "request_key": str(uuid4()), "data_fingerprint": FP}
    assert auth_client.post("/api/ml/training-runs", headers=admin_headers, json=body).status_code == 409


@pytest.fixture
def release_worker(serving_ready, monkeypatch):
    t = serving_ready
    t.release.status, t.release.active_slot, t.release.policy = "QUEUED", 1, asdict(serving.release_policy())
    t.session.commit()
    @contextmanager
    def fixture_session():
        yield t.session
    monkeypatch.setattr(release_tasks, "get_session_factory", lambda: fixture_session)
    monkeypatch.setattr(release_tasks, "read_only_session", fixture_session)
    class NoThreadLease(release_tasks.ReleaseLease):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return None
    monkeypatch.setattr(release_tasks, "ReleaseLease", NoThreadLease)
    monkeypatch.setattr(serving, "_evaluated", lambda *args, **kwargs: (t.version, t.run, {}, {}))
    monkeypatch.setattr(serving, "_source", lambda *args, **kwargs: SimpleNamespace(fingerprint=FP))
    monkeypatch.setattr(serving, "_catalog", lambda *args, **kwargs: ([t.product], "b" * 64))
    monkeypatch.setattr("app.ml.serving.publish_release", lambda *args, **kwargs: {"artifact_ref": "fixture-controlled/manifest.json", "manifest_sha256": FP, "qa": {}, "history_qa": {}})
    return t


def test_release_worker_claim_and_terminal_replay(release_worker):
    t = release_worker
    result = release_tasks.execute_release(t.release.id, t.release.task_id)
    assert result["status"] == "READY"
    t.session.refresh(t.release)
    assert t.release.active_slot is None and t.release.claim_token is not None
    assert [e["stage"] for e in t.release.stage_history] == ["REFITTING", "READY"]
    assert release_tasks.execute_release(t.release.id, t.release.task_id)["status"] == "IGNORED"


def test_release_worker_source_change_fails_without_activation(release_worker, monkeypatch):
    t = release_worker
    monkeypatch.setattr(serving, "_source", lambda *args, **kwargs: SimpleNamespace(fingerprint="c" * 64))
    assert release_tasks.execute_release(t.release.id, t.release.task_id)["status"] == "FAILED"
    t.session.refresh(t.release)
    assert t.release.status == "FAILED" and t.release.active_slot is None and t.release.active_horizon is None
    assert "changed during" in t.release.error_summary


def test_release_worker_does_not_run_wrong_task(release_worker):
    t = release_worker
    assert release_tasks.execute_release(t.release.id, str(uuid4()))["status"] == "IGNORED"
    assert t.release.claim_token is None


def test_release_recovery_refuses_live_worker(release_worker, auth_client, admin_headers):
    from sqlalchemy import text

    from app.core.database import get_database_engine
    t = release_worker
    t.release.created_at = utc_now() - timedelta(hours=1)
    t.session.commit()
    with get_database_engine().connect() as connection:
        assert connection.execute(text("SELECT GET_LOCK(:name,0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        try:
            assert auth_client.post("/api/ml/releases/recover-stale", headers=admin_headers).json() == {"recovered": 0}
        finally:
            connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})
    assert auth_client.post("/api/ml/releases/recover-stale", headers=admin_headers).json() == {"recovered": 1}
    t.session.refresh(t.release)
    assert t.release.status == "FAILED" and t.release.active_slot is None
