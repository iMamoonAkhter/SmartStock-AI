"""Actual MySQL InnoDB independent-session checkout/stock/return races.

Only explicitly generated UUID-owned stores are committed. Cleanup proves
ownership at runtime before deleting their exact store-scoped fixture rows.
No source computation, stock operation, allocation or transaction is mocked.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Lock
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pos_helpers import (
    PosWorld,
    authorization,
    post_return,
    post_sale,
    receipt_payload,
    receive,
    reconciliation,
    return_payload,
    sale_payload,
)
from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.database import Base, get_database_engine, get_database_session
from app.main import create_app
from app.models import (
    Category,
    InventoryBatch,
    PosReturn,
    PosReturnAllocation,
    PosReturnItem,
    PosSale,
    PosSaleBatchAllocation,
    PosSaleItem,
    Product,
    Role,
    StockAdjustment,
    StockMovement,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.services import inventory

pytestmark = pytest.mark.integration


def require_owned(condition):
    if not condition:
        raise RuntimeError("POS concurrency cleanup ownership could not be proved; fixture retained.")


@pytest.fixture
def concurrent_pos_world(auth_settings):
    engine = get_database_engine()
    nonce = uuid4().hex
    codes = [f"P8-CONCURRENT-{letter}-{nonce}" for letter in ("A", "B")]
    emails = {name: f"p8-{name}-{nonce}@example.test" for name in ("admin", "admin2", "cashier", "cashier2", "foreign")}
    with Session(engine, expire_on_commit=False) as session:
        stores = [Store(code=code, name="Explicit UUID-owned synthetic POS concurrency store") for code in codes]
        users = {name: User(full_name=f"Synthetic POS {name}", email=email, password_hash="not-a-login-credential") for name, email in emails.items()}
        session.add_all(stores + list(users.values()))
        session.flush()
        for name, user in users.items():
            store = stores[1] if name == "foreign" else stores[0]
            role = Role.CASHIER if name.startswith("cashier") else Role.ADMIN
            session.add(StoreMembership(store_id=store.id, user_id=user.id, role=role))
        categories = [Category(store_id=store.id, name="UUID synthetic POS concurrency category") for store in stores]
        supplier = Supplier(store_id=stores[0].id, name="UUID synthetic POS concurrency supplier")
        session.add_all(categories + [supplier])
        session.flush()
        milk = Product(store_id=stores[0].id, category_id=categories[0].id, name="Synthetic concurrent fractional milk", sku="P8-CONCURRENT-MILK", barcode="0000123456789", unit="litre", purchase_price=Decimal("5.00"), selling_price=Decimal("10.01"), minimum_stock=Decimal("10.000"))
        bread = Product(store_id=stores[0].id, category_id=categories[0].id, name="Synthetic concurrent bread", sku="P8-CONCURRENT-BREAD", purchase_price=Decimal("1.00"), selling_price=Decimal("3.25"))
        foreign = Product(store_id=stores[1].id, category_id=categories[1].id, name="Synthetic foreign milk", sku="P8-CONCURRENT-MILK", barcode="0000123456789", purchase_price=Decimal("5.00"), selling_price=Decimal("10.01"))
        session.add_all([milk, bread, foreign])
        session.commit()
        world = PosWorld(engine=engine, nonce=nonce, codes=codes, users=users, stores=stores, milk=milk, bread=bread, foreign=foreign, supplier=supplier,
                                auth=SimpleNamespace(store=stores[0], other_store=stores[1], admin=users["admin"], cashier=users["cashier"]),
                                admin_headers=authorization(users["admin"], stores[0]), admin2_headers=authorization(users["admin2"], stores[0]),
                                cashier_headers=authorization(users["cashier"], stores[0]), other_cashier_headers=authorization(users["cashier2"], stores[0]),
                                foreign_headers=authorization(users["foreign"], stores[1]))
    app = create_app()

    def independent_session():
        with Session(engine, expire_on_commit=False) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise

    app.dependency_overrides[get_database_session] = independent_session
    world.app = app
    try:
        yield world
    finally:
        app.dependency_overrides.clear()
        # Verify ALL identities before the first deletion. These checks remain
        # active under python -O, unlike assertion-based ownership guards.
        with engine.begin() as connection:
            for store, code in zip(stores, codes, strict=True):
                require_owned(connection.scalar(select(Store.code).where(Store.id == store.id)) == code)
                require_owned(code.endswith(nonce))
            for name, user in users.items():
                require_owned(connection.scalar(select(User.email).where(User.id == user.id)) == emails[name])
                expected_store = stores[1].id if name == "foreign" else stores[0].id
                memberships = connection.scalars(select(StoreMembership.store_id).where(StoreMembership.user_id == user.id)).all()
                require_owned(memberships == [expected_store])
            expected_users = {user.id for user in users.values()}
            require_owned(set(connection.scalars(select(StoreMembership.user_id).where(StoreMembership.store_id.in_([store.id for store in stores])))) == expected_users)
            for product in (milk, bread, foreign):
                require_owned(connection.scalar(select(Product.sku).where(Product.id == product.id, Product.store_id == product.store_id)) == product.sku)
            # Ledger -> allocation -> item -> sale forms a DAG. Metadata's FK
            # order includes the two additive allocation hooks on the ledger.
            for table in reversed(Base.metadata.sorted_tables):
                if table.name not in {"stores", "users"} and "store_id" in table.c:
                    connection.execute(delete(table).where(table.c.store_id.in_([store.id for store in stores])))
            for store, code in zip(stores, codes, strict=True):
                connection.execute(delete(Store).where(Store.id == store.id, Store.code == code))
            for name, user in users.items():
                connection.execute(delete(User).where(User.id == user.id, User.email == emails[name]))


def race(world, commands):
    barrier = Barrier(len(commands))

    def dispatch(command):
        method, path, headers, payload = command
        # Distinct TestClient requests obtain separate SQLAlchemy Sessions and
        # actual pooled MySQL connections; no shared savepoint serializes them.
        with TestClient(world.app) as client:
            barrier.wait(timeout=20)
            response = client.request(method, path, headers=headers, json=payload)
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        return list(pool.map(dispatch, commands))


def checkout(w, payload=None, headers=None):
    return "POST", "/api/pos/sales", headers or w.cashier_headers, payload or sale_payload(w)


def counts(world):
    with Session(world.engine) as session:
        result = {model.__tablename__: session.scalar(select(func.count()).select_from(model).where(model.store_id == world.auth.store.id)) for model in (PosSale, PosSaleItem, PosSaleBatchAllocation, PosReturn, PosReturnItem, PosReturnAllocation, StockMovement, StockAdjustment)}
        result["remaining"] = session.scalar(select(func.coalesce(func.sum(InventoryBatch.remaining_quantity), 0)).where(InventoryBatch.store_id == world.auth.store.id))
        result["ledger"] = session.scalar(select(func.coalesce(func.sum(StockMovement.quantity_change), 0)).where(StockMovement.store_id == world.auth.store.id))
        assert result["remaining"] == result["ledger"]
        assert all(value >= 0 for value in session.scalars(select(InventoryBatch.remaining_quantity).where(InventoryBatch.store_id == world.auth.store.id)))
        return result


def test_two_cashiers_race_for_last_stock_exactly_one_sale_commits(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="1")
    results = race(w, [checkout(w), checkout(w, headers=w.other_cashier_headers)])
    assert sorted(status for status, _ in results) == [201, 409], results
    current = counts(w)
    assert current["remaining"] == Decimal("0.000") and current["pos_sales"] == current["pos_sale_items"] == current["pos_sale_batch_allocations"] == 1
    assert current["stock_movements"] == 2


def test_concurrent_identical_operation_key_commits_one_sale_and_identical_replay(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
    payload = sale_payload(w)
    results = race(w, [checkout(w, payload), checkout(w, payload)])
    assert sorted(status for status, _ in results) == [200, 201], results
    assert results[0][1] == results[1][1]
    current = counts(w)
    assert current["remaining"] == Decimal("9.000") and current["pos_sales"] == 1 and current["stock_movements"] == 2


def test_concurrent_same_key_different_payload_has_one_winner_one_conflict(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
    payload = sale_payload(w)
    other = payload | {"cash_tendered": "1001.00"}
    results = race(w, [checkout(w, payload), checkout(w, other)])
    assert sorted(status for status, _ in results) == [201, 409], results
    current = counts(w)
    assert current["remaining"] == Decimal("9.000") and current["pos_sales"] == 1 and current["stock_movements"] == 2


@pytest.mark.parametrize("kind", ["DAMAGE", "ADJUSTMENT_OUT"])
def test_checkout_racing_existing_inventory_deduction_cannot_overdraw(concurrent_pos_world, kind):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
    sale = sale_payload(w, quantity="8")
    adjustment = {"product_id": w.milk.id, "quantity_change": "-8", "movement_type": kind, "reason": "Explicit UUID synthetic race", "idempotency_key": f"p8-adjustment-{uuid4().hex}"}
    results = race(w, [checkout(w, sale), ("POST", "/api/inventory/adjustments", w.admin_headers, adjustment)])
    assert sorted(status for status, _ in results) == [201, 409], results
    assert counts(w)["remaining"] == Decimal("2.000")
    with TestClient(w.app) as client:
        reconciliation(client, w)


def test_checkout_racing_supplier_receipt_preserves_all_committed_stock(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
    results = race(w, [checkout(w, sale_payload(w, quantity="8")), ("POST", "/api/inventory/receipts", w.admin_headers, receipt_payload(w, quantity="5"))])
    assert [status for status, _ in results] == [201, 201], results
    current = counts(w)
    assert current["remaining"] == Decimal("7.000") and current["pos_sales"] == 1
    with TestClient(w.app) as client:
        reconciliation(client, w)


def test_checkout_racing_return_restock_cannot_lose_updates_or_sell_uncommitted_units(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
        original = post_sale(client, w, quantity="8")
    returned = return_payload(original, quantity="4")
    results = race(w, [checkout(w, sale_payload(w, quantity="2"), w.other_cashier_headers), ("POST", f"/api/pos/sales/{original['id']}/returns", w.admin_headers, returned)])
    assert [status for status, _ in results] == [201, 201], results
    current = counts(w)
    assert current["remaining"] == Decimal("4.000") and current["pos_sales"] == 2 and current["pos_returns"] == 1
    with TestClient(w.app) as client:
        reconciliation(client, w)


def test_two_admins_partial_returns_serialize_cumulative_quantity_and_refund_cap(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
        sale = post_sale(client, w, quantity="10")
    commands = [("POST", f"/api/pos/sales/{sale['id']}/returns", headers, return_payload(sale, quantity="7")) for headers in (w.admin_headers, w.admin2_headers)]
    results = race(w, commands)
    assert sorted(status for status, _ in results) == [201, 409], results
    current = counts(w)
    assert current["remaining"] == Decimal("7.000") and current["pos_returns"] == current["pos_return_items"] == 1
    with Session(w.engine) as session:
        assert session.scalar(select(func.sum(PosReturn.refund_amount)).where(PosReturn.store_id == w.auth.store.id)) == Decimal("70.07")


def test_same_return_key_concurrently_creates_one_refund_and_one_positive_movement(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
        sale = post_sale(client, w, quantity="3")
    body = return_payload(sale, quantity="2")
    command = ("POST", f"/api/pos/sales/{sale['id']}/returns", w.admin_headers, body)
    results = race(w, [command, command])
    assert sorted(status for status, _ in results) == [200, 201], results
    assert results[0][1] == results[1][1]
    current = counts(w)
    assert current["remaining"] == Decimal("9.000") and current["pos_returns"] == current["pos_return_allocations"] == 1
    assert current["stock_movements"] == 3


def test_network_retry_after_committed_return_and_application_restart_preserves_sale_snapshot(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="5")
        payload = sale_payload(w, quantity="2")
        sale = post_sale(client, w, payload)
        post_return(client, w, sale, quantity="1")
    # A second application/session reads actual committed rows rather than the
    # identity map or savepoint of the initial checkout.
    with TestClient(w.app) as client:
        replay = client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
        assert replay.status_code == 200 and replay.json() == sale
        detail = client.get(f"/api/pos/sales/{sale['id']}", headers=w.cashier_headers)
        assert detail.status_code == 200 and detail.json()["refunded_total"] == "10.01"
        assert detail.json()["items"][0]["returnable_quantity"] == "1.000"
    assert counts(w)["remaining"] == Decimal("4.000")


def test_store_isolation_blocks_foreign_product_sale_receipt_and_return(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="5")
        sale = post_sale(client, w)
        assert client.get(f"/api/pos/sales/{sale['id']}", headers=w.foreign_headers).status_code == 404
        assert client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.foreign_headers, json=return_payload(sale)).status_code == 404
        payload = sale_payload(w)
        payload["items"][0]["product_id"] = w.foreign.id
        assert client.post("/api/pos/sales", headers=w.cashier_headers, json=payload).status_code == 404
    current = counts(w)
    assert current["remaining"] == Decimal("4.000") and current["pos_sales"] == 1 and current["pos_returns"] == 0


def test_many_distinct_cashiers_intents_never_reuse_receipt_numbers(concurrent_pos_world):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="10")
    results = race(w, [checkout(w, sale_payload(w), w.cashier_headers if index % 2 else w.other_cashier_headers) for index in range(4)])
    assert all(status == 201 for status, _ in results), results
    assert len({body["receipt_number"] for _, body in results}) == 4
    current = counts(w)
    assert current["pos_sales"] == 4 and current["remaining"] == Decimal("6.000")


def test_real_innodb_deadlock_retries_whole_pos_transaction_without_partial_sale(concurrent_pos_world, monkeypatch):
    w = concurrent_pos_world
    with TestClient(w.app) as client:
        receive(client, w, quantity="5")
    barrier, guard = Barrier(2), Lock()
    original_lock = inventory._lock_store
    attempts, deadlocks = [], []

    def competing_lock(session, store_id):
        original_lock(session, store_id)
        if store_id != w.auth.store.id:
            return
        with guard:
            attempts.append(store_id)
            first = len(attempts) == 1
        if first:
            barrier.wait(timeout=20)
            try:
                # Test-only competing transaction establishes the opposite
                # order; actual MySQL chooses a victim and emits error 1213.
                session.scalar(select(Store.id).where(Store.id == w.auth.other_store.id).with_for_update())
            except OperationalError as error:
                if error.orig.args[0] == 1213:
                    deadlocks.append("pos")
                raise

    monkeypatch.setattr(inventory, "_lock_store", competing_lock)

    def blocker():
        with Session(w.engine) as session:
            session.scalar(select(Store.id).where(Store.id == w.auth.other_store.id).with_for_update())
            # Give the blocker more rollback work; InnoDB ordinarily chooses
            # the smaller POS transaction as its deadlock victim.
            other = session.get(Product, w.foreign.id)
            other.description = "UUID-owned temporary deadlock blocker update"
            session.flush()
            barrier.wait(timeout=20)
            try:
                session.scalar(select(Store.id).where(Store.id == w.auth.store.id).with_for_update())
            except OperationalError as error:
                assert error.orig.args[0] == 1213
                deadlocks.append("blocker")
            finally:
                session.rollback()

    def checkout_request():
        with TestClient(w.app) as client:
            response = client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        holding = pool.submit(blocker)
        selling = pool.submit(checkout_request)
        status, body = selling.result(timeout=40)
        holding.result(timeout=40)
    assert deadlocks and status == 201, (deadlocks, status, body)
    assert len(attempts) == (2 if "pos" in deadlocks else 1)
    current = counts(w)
    assert current["remaining"] == Decimal("4.000") and current["pos_sales"] == current["pos_sale_items"] == current["pos_sale_batch_allocations"] == 1
    assert current["stock_movements"] == 2
