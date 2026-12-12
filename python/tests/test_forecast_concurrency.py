"""Real separate MySQL transactions for serving intent/activation races.

Source/model computation is deterministic here; real native refitting and
worker/HTTP persistence are exercised by the live Phase 7 verifier separately.
Only UUID-owned committed fixture records are removed, in guarded FK order.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.database import Base, get_database_engine, get_database_session
from app.core.security import issue_access_token
from app.main import create_app
from app.models import (
    Category,
    MLForecastPoint,
    MLForecastRun,
    MLModelActivationEvent,
    MLModelRelease,
    MLModelVersion,
    MLTrainingRun,
    Product,
    Role,
    Store,
    StoreMembership,
    User,
)
from app.models.common import utc_now
from app.services import inventory, ml, serving

pytestmark = pytest.mark.integration
FP = "a" * 64
CATALOG = "b" * 64


@pytest.fixture
def concurrent_forecast_world(auth_settings, monkeypatch):
    engine = get_database_engine()
    suffix = uuid4().hex
    owned = []
    with Session(engine, expire_on_commit=False) as session:
        for letter in ("A", "B"):
            code = f"P7-CONCURRENT-{letter}-{suffix}"
            email = f"p7-concurrent-{letter.lower()}-{suffix}@example.test"
            store = Store(code=code, name="Isolated synthetic Phase 7 concurrency verification")
            user = User(full_name="Synthetic Phase 7 concurrency verifier", email=email, password_hash="not-a-login-credential")
            session.add_all([store, user])
            session.flush()
            membership = StoreMembership(store_id=store.id, user_id=user.id, role=Role.ADMIN)
            category = Category(store_id=store.id, name="Synthetic concurrency category")
            session.add_all([membership, category])
            session.flush()
            product = Product(store_id=store.id, category_id=category.id, sku="SYNTHETIC-P7-CONCURRENT",
                              name="Synthetic fractional concurrency product", purchase_price=Decimal("1.00"),
                              selling_price=Decimal("2.00"), unit="kg")
            run = MLTrainingRun(store_id=store.id, created_by_user_id=user.id, dataset_type="store_history",
                dataset_fingerprint=FP, dataset_snapshot={}, configuration={}, request_key=str(uuid4()),
                request_hash=FP, task_id=str(uuid4()), status="COMPLETED", active_slot=None,
                selected_candidate="last_observed", stage_history=[], result_summary={})
            session.add_all([product, run])
            session.flush()
            version = MLModelVersion(store_id=store.id, training_run_id=run.id, dataset_type="store_history",
                granularity="Clearly synthetic concurrency fixture", format="baseline-json",
                artifact_reference=f"stores/{store.id}/{run.id}/manifest.json", artifact_checksum=FP,
                features=[], encoders={}, hyperparameters={}, dependency_versions={}, metrics={},
                selected_candidate="last_observed", runtime_seconds=0)
            session.add(version)
            session.flush()
            cutoff = inventory.local_date(store) - timedelta(days=1)
            releases = []
            for _ in range(2):
                release = MLModelRelease(store_id=store.id, created_by_user_id=user.id,
                    source_version_id=version.id, source_run_id=run.id, selected_candidate="last_observed",
                    training_cutoff=cutoff, as_of=utc_now(), dataset_fingerprint=FP, catalog_fingerprint=CATALOG,
                    request_key=str(uuid4()), request_hash=FP, task_id=str(uuid4()), status="READY",
                    active_slot=None, qa={}, policy={}, stage_history=[], artifact_reference="synthetic-fixture-only",
                    artifact_checksum=FP)
                session.add(release)
                releases.append(release)
            session.flush()
            owned.append(SimpleNamespace(store=store, user=user, product=product, run=run, version=version,
                                         releases=releases, cutoff=cutoff, code=code, email=email))
        session.commit()
        for item in owned:
            item.headers = {"Authorization": f"Bearer {issue_access_token(item.user.id, item.store.id).token}"}
    app = create_app()

    def independent_session():
        with Session(engine, expire_on_commit=False) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise

    app.dependency_overrides[get_database_session] = independent_session
    monkeypatch.setattr(serving, "_release_stale", lambda *args, **kwargs: False)
    monkeypatch.setattr(serving, "_verify_release", lambda *args, **kwargs: (None, {}))

    def source(session, admin, **kwargs):
        item = next(item for item in owned if item.store.id == admin.store.id)
        return SimpleNamespace(fingerprint=FP), [item.product], CATALOG, {"passed": True}

    def predictions(dataset, model, manifest, **kwargs):
        # _validate_source attaches only the caller's product below; the manifest
        # is intentionally replaced by a controlled metadata boundary in tests.
        product_id = dataset.product_id
        cutoff = dataset.cutoff
        return [{"product_id": product_id, "series_id": f"product:{product_id}",
                 "date": (cutoff + timedelta(days=step)).isoformat(), "predicted_quantity": "1.125"}
                for step in range(1, 8)]

    def serving_source(session, admin, **kwargs):
        result, products, catalog, qa = source(session, admin, **kwargs)
        item = next(item for item in owned if item.store.id == admin.store.id)
        result.product_id, result.cutoff = item.product.id, item.cutoff
        return result, products, catalog, qa

    monkeypatch.setattr(serving, "_validate_source", serving_source)
    monkeypatch.setattr("app.ml.serving.forecast_release", predictions)
    world = SimpleNamespace(app=app, engine=engine, a=owned[0], b=owned[1])
    try:
        yield world
    finally:
        app.dependency_overrides.clear()
        with engine.begin() as connection:
            for item in owned:
                assert connection.scalar(select(Store.code).where(Store.id == item.store.id)) == item.code
                assert connection.scalar(select(User.email).where(User.id == item.user.id)) == item.email
                memberships = connection.scalars(select(StoreMembership.store_id).where(StoreMembership.user_id == item.user.id)).all()
                assert memberships == [item.store.id]
                assert connection.scalar(select(Product.sku).where(Product.id == item.product.id, Product.store_id == item.store.id)) == "SYNTHETIC-P7-CONCURRENT"
                assert connection.scalar(select(Product.selling_price).where(Product.id == item.product.id)) == Decimal("2.00")
                for table in reversed(Base.metadata.sorted_tables):
                    if table.name not in {"stores", "users"} and "store_id" in table.c:
                        connection.execute(delete(table).where(table.c.store_id == item.store.id))
                connection.execute(delete(Store).where(Store.id == item.store.id, Store.code == item.code))
                connection.execute(delete(User).where(User.id == item.user.id, User.email == item.email))


def activation(**changes):
    return {"request_key": str(uuid4()), "reason": "Reviewed synthetic concurrency QA and signed bias",
            "review_acknowledged": True} | changes


def generation(item, **changes):
    return {"request_key": str(uuid4()), "release_id": item.releases[0].id,
            "as_of": utc_now().replace(tzinfo=UTC).isoformat(), "fully_observed_through": item.cutoff.isoformat(),
            "horizon": 7, "data_fingerprint": FP} | changes


def race(world, commands):
    barrier = Barrier(len(commands))

    def request(command):
        item, path, payload = command
        # Each request has a distinct SQLAlchemy Session and actual MySQL
        # connection; synchronization happens before either POST is dispatched.
        with TestClient(world.app) as client:
            barrier.wait(timeout=15)
            response = client.post(path, headers=item.headers, json=payload)
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(commands)) as executor:
        return list(executor.map(request, commands))


def activate(world, item):
    with TestClient(world.app) as client:
        result = client.post(f"/api/ml/releases/{item.releases[0].id}/activate", headers=item.headers, json=activation())
        assert result.status_code == 200, result.text


def count(session, model, item):
    return session.scalar(select(func.count()).select_from(model).where(model.store_id == item.store.id))


def test_concurrent_identical_activation_has_one_audit_and_identical_replay(concurrent_forecast_world):
    world, item = concurrent_forecast_world, concurrent_forecast_world.a
    payload = activation()
    path = f"/api/ml/releases/{item.releases[0].id}/activate"
    results = race(world, [(item, path, payload), (item, path, payload)])
    assert [status for status, _ in results] == [200, 200], results
    assert results[0][1] == results[1][1]
    with Session(world.engine) as session:
        assert count(session, MLModelActivationEvent, item) == 1
        assert session.get(MLModelRelease, item.releases[0].id).status == "ACTIVE"


def test_concurrent_different_activation_serializes_one_active_horizon_and_supersede(concurrent_forecast_world):
    world, item = concurrent_forecast_world, concurrent_forecast_world.a
    commands = [(item, f"/api/ml/releases/{release.id}/activate", activation()) for release in item.releases]
    results = race(world, commands)
    assert [status for status, _ in results] == [200, 200], results
    with Session(world.engine) as session:
        rows = session.scalars(select(MLModelRelease).where(MLModelRelease.store_id == item.store.id)).all()
        assert sorted(row.status for row in rows) == ["ACTIVE", "INACTIVE"]
        assert sum(row.active_horizon == 7 for row in rows) == 1
        actions = session.scalars(select(MLModelActivationEvent.action).where(MLModelActivationEvent.store_id == item.store.id)).all()
        assert sorted(actions) == ["ACTIVATE", "ACTIVATE", "SUPERSEDE"]


def test_concurrent_identical_generation_commits_one_run_and_seven_points(concurrent_forecast_world):
    world, item = concurrent_forecast_world, concurrent_forecast_world.a
    activate(world, item)
    payload = generation(item)
    results = race(world, [(item, "/api/forecasts/generate", payload)] * 2)
    assert sorted(status for status, _ in results) == [200, 201], results
    assert results[0][1] == results[1][1]
    with Session(world.engine) as session:
        assert count(session, MLForecastRun, item) == 1
        assert count(session, MLForecastPoint, item) == 7
        assert count(session, MLForecastRun, world.b) == 0


def test_concurrent_same_generation_key_changed_payload_has_one_winner_and_conflict(concurrent_forecast_world):
    world, item = concurrent_forecast_world, concurrent_forecast_world.a
    activate(world, item)
    payload = generation(item)
    other = payload | {"as_of": (utc_now().replace(tzinfo=UTC) - timedelta(seconds=1)).isoformat()}
    results = race(world, [(item, "/api/forecasts/generate", body) for body in (payload, other)])
    assert sorted(status for status, _ in results) == [201, 409], results
    with Session(world.engine) as session:
        assert count(session, MLForecastRun, item) == 1
        assert count(session, MLForecastPoint, item) == 7


def test_concurrent_deactivation_and_generation_never_use_an_inactive_release(concurrent_forecast_world):
    world, item = concurrent_forecast_world, concurrent_forecast_world.a
    activate(world, item)
    results = race(world, [(item, f"/api/ml/releases/{item.releases[0].id}/deactivate", activation()),
                           (item, "/api/forecasts/generate", generation(item))])
    assert results[0][0] == 200 and results[1][0] in {201, 409}, results
    with Session(world.engine) as session:
        assert session.get(MLModelRelease, item.releases[0].id).status == "INACTIVE"
        expected = int(results[1][0] == 201)
        assert count(session, MLForecastRun, item) == expected
        assert count(session, MLForecastPoint, item) == expected * 7


def test_concurrent_cross_store_training_and_release_share_one_cpu_admission(concurrent_forecast_world, monkeypatch):
    world = concurrent_forecast_world
    sent = []
    monkeypatch.setattr(ml, "manifest", lambda *args: {"available": True, "eligibility": {"can_train": True}, "fingerprint": FP, "quality": {}})
    monkeypatch.setattr(ml, "publish_training_task", lambda run_id, task_id: sent.append(("training", run_id)))
    monkeypatch.setattr(serving, "publish_release_task", lambda release_id, task_id: sent.append(("release", release_id)))
    monkeypatch.setattr("app.ml.serving.review_evaluation", lambda *args, **kwargs: {"passed": True, "warnings": []})

    def evaluated_source(session, admin, version_id, **kwargs):
        version = session.get(MLModelVersion, version_id)
        assert version.store_id == admin.store.id
        return version, session.get(MLTrainingRun, version.training_run_id), {}, {}

    monkeypatch.setattr(serving, "_evaluated", evaluated_source)
    training = {"request_key": str(uuid4()), "dataset_type": "store_history", "horizon": 7, "preset": "development", "data_fingerprint": FP}
    release = generation(world.b)
    release.pop("release_id")
    release["review_acknowledged"] = True
    results = race(world, [(world.a, "/api/ml/training-runs", training),
                           (world.b, f"/api/ml/models/{world.b.version.id}/release", release)])
    assert sorted(status for status, _ in results) == [202, 409], results
    assert len(sent) == 1
    with Session(world.engine) as session:
        run_slots = session.scalar(select(func.count()).select_from(MLTrainingRun).where(MLTrainingRun.active_slot == 1))
        release_slots = session.scalar(select(func.count()).select_from(MLModelRelease).where(MLModelRelease.active_slot == 1))
        assert run_slots + release_slots == 1
