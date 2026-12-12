"""Committed UUID-only MySQL races with individually proved ID cleanup.

These tests use independent sessions and real locks, intents and audit records.
Only the pure qualifying assembler is substituted, and SQL sources stay TEST.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pos_helpers import PosWorld, authorization
from reviewed_helpers import (
    PREFIX,
    approval_payload,
    assessment_payload,
    install_simulated_eligibility,
    seed_imported_history,
    training_payload,
)
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from test_data_quality import source

from app.core.database import Base, get_database_engine, get_database_session
from app.main import create_app
from app.models import (
    Category,
    MLTrainingRun,
    Product,
    Role,
    Store,
    StoreMembership,
    User,
)
from app.models.reviewed_datasets import (
    ReviewedDataset,
    ReviewedDatasetEvent,
    ReviewedDatasetTrainingLink,
)
from app.services import inventory, ml

pytestmark = pytest.mark.integration


def owned(condition):
    if not condition:
        raise RuntimeError("Phase 10 UUID fixture ownership uncertain; records retained without cleanup.")


@pytest.fixture
def concurrent_reviewed_world(auth_settings):
    engine, nonce = get_database_engine(), uuid4().hex
    code = f"P10-CONCURRENT-{nonce}"
    emails = {name: f"p10-{name}-{nonce}@example.test" for name in ("admin", "admin2", "cashier")}
    with Session(engine, expire_on_commit=False) as session:
        store = Store(code=code, name="Explicit UUID-owned SYNTHETIC Phase 10 concurrency store")
        users = {name: User(full_name=f"SYNTHETIC Phase 10 {name}", email=email, password_hash="not-a-login-credential") for name, email in emails.items()}
        session.add_all([store, *users.values()])
        session.flush()
        memberships = [StoreMembership(store_id=store.id, user_id=user.id, role=Role.CASHIER if name == "cashier" else Role.ADMIN) for name, user in users.items()]
        category = Category(store_id=store.id, name=f"SYNTHETIC Phase 10 {nonce}")
        session.add_all([category, *memberships])
        session.flush()
        product = Product(store_id=store.id, category_id=category.id, sku=f"P10-{nonce[:16]}",
                          name="Explicit SYNTHETIC Phase 10 milk", unit="litre", selling_price=Decimal("10.01"), purchase_price=Decimal("5.00"))
        session.add(product)
        session.commit()
        w = PosWorld(engine=engine, nonce=nonce, codes=[code], stores=[store], users=users, milk=product,
                     auth=SimpleNamespace(store=store, admin=users["admin"], cashier=users["cashier"]),
                     admin_headers=authorization(users["admin"], store), admin2_headers=authorization(users["admin2"], store),
                     cashier_headers=authorization(users["cashier"], store), today=inventory.local_date(store),
                     reviewed_nonce=nonce)
        w.reviewed_end = w.today - timedelta(days=1)
        original = {"categories": {category.id}, "products": {product.id}, "store_memberships": {item.id for item in memberships}}
    app = create_app()
    def independent_session():
        with Session(engine, expire_on_commit=False) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise
    app.dependency_overrides[get_database_session] = independent_session
    w.app = app
    try:
        yield w
    finally:
        app.dependency_overrides.clear()
        with engine.begin() as connection:
            stored = connection.execute(select(Store.code, Store.name).where(Store.id == store.id)).one()
            owned(stored.code == code and stored.name == "Explicit UUID-owned SYNTHETIC Phase 10 concurrency store" and code.endswith(nonce))
            user_ids = {user.id for user in users.values()}
            for name, user in users.items():
                owned(connection.scalar(select(User.email).where(User.id == user.id)) == emails[name])
                owned(set(connection.scalars(select(StoreMembership.store_id).where(StoreMembership.user_id == user.id))) <= {store.id})
            owned(set(connection.scalars(select(StoreMembership.user_id).where(StoreMembership.store_id == store.id))) <= user_ids)
            captured, all_rows = {}, {}
            for table in Base.metadata.sorted_tables:
                if "store_id" not in table.c:
                    continue
                current = list(connection.execute(select(table).where(table.c.store_id == store.id)).mappings())
                all_rows[table.name] = current
                if table.name in original:
                    expected = original[table.name]
                    actual = {row["id"] for row in current}
                    owned(actual <= expected if table.name == "store_memberships" else actual == expected)
                for row in current:
                    for actor in ("created_by_user_id", "actor_user_id", "user_id"):
                        if row.get(actor) is not None:
                            owned(row[actor] in user_ids)
                    if table.name == "dataset_imports":
                        owned(row["original_filename"].startswith("explicit-synthetic-phase10-") and row["source_system"] == "PHASE10_TEST_EXPORT")
                    if table.name == "historical_sales":
                        owned(row["source_system"] == "PHASE10_TEST_EXPORT" and row["invoice_number"].startswith("SYNTHETIC-") and row["product_id"] == product.id)
                    if table.name == "sales_source_registry":
                        owned(row["source_system"] == "PHASE10_TEST_EXPORT" and row["classification"] == "TEST")
                    if table.name == "ml_training_runs":
                        owned(row["dataset_type"] == "reviewed_sales" and row["request_key"].startswith("p10-train-"))
                    if table.name in {"ml_model_versions", "ml_evaluation_results", "ml_forecast_releases", "pos_sales", "stock_movements"}:
                        owned(False)  # No fitting, release, POS or stock changes belong to this race fixture.
                captured[table.name] = [(row["id"], row["store_id"]) for row in current]
            dataset_ids = {row["id"] for row in all_rows["ml_reviewed_datasets"]}
            run_ids = {row["id"] for row in all_rows["ml_training_runs"]}
            source_ids = {row["id"] for row in all_rows["sales_source_registry"]}
            for name in ("ml_reviewed_dataset_sources", "ml_reviewed_dataset_products", "ml_reviewed_dataset_blocks", "ml_reviewed_dataset_events", "ml_reviewed_dataset_training_links"):
                for row in all_rows[name]:
                    owned(row["dataset_id"] in dataset_ids)
                    if name.endswith("_sources"):
                        owned(row["source_id"] in source_ids)
                    if name.endswith("_products"):
                        owned(row["product_id"] == product.id)
                    if name.endswith("_training_links"):
                        owned(row["training_run_id"] in run_ids)
            for table in reversed(Base.metadata.sorted_tables):
                for row_id, store_id in captured.get(table.name, []):
                    owned(connection.execute(delete(table).where(table.c.id == row_id, table.c.store_id == store_id)).rowcount == 1)
            owned(connection.execute(delete(Store).where(Store.id == store.id, Store.code == code)).rowcount == 1)
            for name, user in users.items():
                owned(connection.execute(delete(User).where(User.id == user.id, User.email == emails[name])).rowcount == 1)


@pytest.fixture
def race_case(concurrent_reviewed_world, monkeypatch):
    w = concurrent_reviewed_world
    with TestClient(w.app) as client:
        w.registered = source(client, w, system="PHASE10_TEST_EXPORT", kind="IMPORTED_HISTORY")
    with Session(w.engine, expire_on_commit=False) as session:
        w.session = session
        seed_imported_history(w, days=35, products=[w.milk])
    w.reviewed_body = assessment_payload(w, [w.registered["id"]])
    install_simulated_eligibility(w, monkeypatch)
    w.sent = []
    monkeypatch.setattr(ml, "publish_training_task", lambda *args: w.sent.append(args))
    with TestClient(w.app) as client:
        response = client.post(PREFIX + "/assess", headers=w.admin_headers, json=w.reviewed_body)
        assert response.status_code == 201, response.text
        w.assessed = response.json()
    return w


def concurrent(w, path, bodies):
    barrier = Barrier(len(bodies))
    def send(body):
        with TestClient(w.app) as client:
            barrier.wait(timeout=30)
            response = client.post(path, headers=w.admin_headers, json=body)
            return response.status_code, response.json()
    with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
        return list(pool.map(send, bodies))


def query(w, model):
    with Session(w.engine) as session:
        return list(session.scalars(select(model).where(model.store_id == w.auth.store.id)))


@pytest.mark.parametrize("mode", ["identical", "conflicting", "new_key"])
def test_independent_approvals_serialize_one_version_and_one_audit(race_case, mode):
    w = race_case
    body = approval_payload(w.assessed)
    second = body if mode == "identical" else body | ({"reason": "Different explicit SYNTHETIC approval"} if mode == "conflicting" else {"idempotency_key": f"new-{uuid4().hex}"})
    result = concurrent(w, PREFIX + f"/{w.assessed['id']}/approve", [body, second])
    assert sorted(status for status, _ in result) == ([200, 201] if mode == "identical" else [201, 409]), result
    if mode == "identical":
        assert result[0][1] == result[1][1]
    assert [event.action for event in query(w, ReviewedDatasetEvent)] == ["ASSESS", "APPROVE"]
    assert query(w, ReviewedDataset)[0].version == 2


@pytest.mark.parametrize("mode", ["identical", "conflicting"])
def test_independent_submissions_commit_one_run_link_and_intent(race_case, mode):
    w = race_case
    with TestClient(w.app) as client:
        response = client.post(PREFIX + f"/{w.assessed['id']}/approve", headers=w.admin_headers, json=approval_payload(w.assessed))
        assert response.status_code == 201, response.text
        approved = response.json()
    body = training_payload(approved)
    second = body if mode == "identical" else body | {"data_fingerprint": "f" * 64}
    result = concurrent(w, "/api/ml/training-runs", [body, second])
    assert sorted(status for status, _ in result) == ([200, 202] if mode == "identical" else [202, 409]), result
    if mode == "identical":
        assert result[0][1] == result[1][1]
    assert len(query(w, MLTrainingRun)) == len(query(w, ReviewedDatasetTrainingLink)) == len(w.sent) == 1


@pytest.mark.parametrize("change", ["unit", "sku", "membership", "late_fact"])
def test_committed_external_change_before_approval_is_current_and_cannot_commit_stale_audit(race_case, change):
    w = race_case
    with Session(w.engine, expire_on_commit=False) as writer:
        if change in {"unit", "sku"}:
            product = writer.scalar(select(Product).where(Product.id == w.milk.id).with_for_update())
            setattr(product, change, "kg" if change == "unit" else "CHANGED-SYNTHETIC-SKU")
        elif change == "membership":
            member = writer.scalar(select(StoreMembership).where(StoreMembership.store_id == w.auth.store.id, StoreMembership.user_id == w.auth.admin.id).with_for_update())
            # Append-only audit intentionally retains this membership FK. Prove
            # hard deletion is refused, then revoke current access explicitly.
            with pytest.raises(IntegrityError), writer.begin_nested():
                writer.delete(member)
                writer.flush()
            member = writer.get(StoreMembership, member.id, populate_existing=True)
            member.is_active = False
        else:
            w.session = writer
            seed_imported_history(w, days=1, products=[w.milk])
        writer.commit()
    with TestClient(w.app) as client:
        response = client.post(PREFIX + f"/{w.assessed['id']}/approve", headers=w.admin_headers, json=approval_payload(w.assessed))
    assert response.status_code in ({401} if change == "membership" else {409}), response.text
    assert [event.action for event in query(w, ReviewedDatasetEvent)] == ["ASSESS"]


def test_approval_waits_for_real_legacy_product_lock_then_observes_changed_identity(race_case):
    w = race_case
    entered = Event()
    with Session(w.engine, expire_on_commit=False) as writer:
        product = writer.scalar(select(Product).where(Product.id == w.milk.id).with_for_update())
        product.unit = "kg"
        writer.flush()
        def approve_after_lock():
            with TestClient(w.app) as client:
                entered.set()
                return client.post(PREFIX + f"/{w.assessed['id']}/approve", headers=w.admin_headers, json=approval_payload(w.assessed))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(approve_after_lock)
            assert entered.wait(10)
            # A real unrelated connection cannot read past this held row lock.
            with Session(w.engine) as probe:
                previous_timeout = probe.scalar(text("SELECT @@SESSION.innodb_lock_wait_timeout"))
                try:
                    probe.execute(text("SET SESSION innodb_lock_wait_timeout=1"))
                    with pytest.raises(OperationalError) as failure:
                        probe.scalar(select(Product).where(Product.id == w.milk.id).with_for_update())
                    assert failure.value.orig.args[0] == 1205
                finally:
                    probe.rollback()
                    probe.execute(text("SET SESSION innodb_lock_wait_timeout=:value"), {"value": previous_timeout})
                    probe.commit()
            assert not future.done()
            writer.commit()
            response = future.result(timeout=30)
    assert response.status_code == 409, response.text
    assert [event.action for event in query(w, ReviewedDatasetEvent)] == ["ASSESS"]


def test_real_mysql_deadlock_is_1213_and_only_uuid_product_rows_are_rolled_back(concurrent_reviewed_world):
    w = concurrent_reviewed_world
    # Use two existing owned lockable rows, never add owner/global contention.
    barrier = Barrier(2)
    def lock_reverse(order):
        with Session(w.engine) as session:
            try:
                for index, model in enumerate(order):
                    if model is Store:
                        session.scalar(select(Store).where(Store.id == w.auth.store.id).with_for_update())
                    else:
                        session.scalar(select(Product).where(Product.id == w.milk.id).with_for_update())
                    if index == 0:
                        barrier.wait(timeout=10)
                session.rollback()
                return "OK"
            except OperationalError as error:
                session.rollback()
                return error.orig.args[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lock_reverse, [(Store, Product), (Product, Store)]))
    assert sorted(map(str, results)) == ["1213", "OK"], results
