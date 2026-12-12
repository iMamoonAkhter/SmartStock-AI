"""Independent MySQL session races for audited Phase 9 writes.

Committed fixtures use fresh UUID stores only. Before the first deletion every
store/user/member/product identity and actor is proved, exact row IDs are
captured, and those exact IDs alone are removed in reverse FK order.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pos_helpers import PosWorld, authorization, receive, sale_payload
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_data_quality import (
    PREFIX,
    candidates,
    day_detail,
    intent,
    period,
    request,
    review_payload,
    scan,
    source,
)

from app.core.database import Base, get_database_engine, get_database_session
from app.main import create_app
from app.models import Category, Product, Role, Store, StoreMembership, Supplier, User
from app.models.data_quality import SalesDayCoverageEvent, SalesOverlapResolution
from app.services import inventory

pytestmark = pytest.mark.integration


def require_owned(condition):
    if not condition:
        raise RuntimeError("Phase 9 fixture ownership is uncertain; all synthetic records retained for review.")


@pytest.fixture
def concurrent_quality_world(auth_settings):
    engine = get_database_engine()
    nonce = uuid4().hex
    codes = [f"P9-CONCURRENT-{letter}-{nonce}" for letter in ("A", "B")]
    emails = {name: f"p9-{name}-{nonce}@example.test" for name in ("admin", "admin2", "cashier", "foreign")}
    with Session(engine, expire_on_commit=False) as session:
        stores = [Store(code=code, name="Explicit UUID-owned synthetic Phase 9 concurrency store") for code in codes]
        users = {name: User(full_name=f"Synthetic quality {name}", email=email,
                            password_hash="not-a-login-credential") for name, email in emails.items()}
        session.add_all(stores + list(users.values()))
        session.flush()
        for name, user in users.items():
            store = stores[1] if name == "foreign" else stores[0]
            session.add(StoreMembership(store_id=store.id, user_id=user.id,
                                         role=Role.CASHIER if name == "cashier" else Role.ADMIN))
        categories = [Category(store_id=store.id, name="Explicit synthetic Phase 9 category") for store in stores]
        supplier = Supplier(store_id=stores[0].id, name="Explicit synthetic Phase 9 supplier")
        session.add_all(categories + [supplier])
        session.flush()
        products = [Product(store_id=store.id, category_id=category.id,
                            name="Explicit synthetic Phase 9 milk", sku="P9-CONCURRENT-MILK",
                            selling_price=Decimal("10.01"), purchase_price=Decimal("5.00"),
                            unit="litre") for store, category in zip(stores, categories, strict=True)]
        session.add_all(products)
        session.commit()
        world = PosWorld(engine=engine, nonce=nonce, stores=stores, codes=codes, users=users,
                         milk=products[0], foreign=products[1], supplier=supplier,
                         auth=SimpleNamespace(store=stores[0], other_store=stores[1],
                                              admin=users["admin"], cashier=users["cashier"]),
                         admin_headers=authorization(users["admin"], stores[0]),
                         admin2_headers=authorization(users["admin2"], stores[0]),
                         cashier_headers=authorization(users["cashier"], stores[0]),
                         foreign_headers=authorization(users["foreign"], stores[1]),
                         today=inventory.local_date(stores[0]))
        world.day = world.today - timedelta(days=3)
        original_ids = {"categories": {item.id for item in categories},
                        "products": {item.id for item in products}, "suppliers": {supplier.id}}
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
        with engine.begin() as connection:
            store_ids = [store.id for store in stores]
            user_ids = {user.id for user in users.values()}
            for store, code in zip(stores, codes, strict=True):
                stored = connection.execute(select(Store.code, Store.name).where(Store.id == store.id)).one()
                require_owned(stored.code == code and code.endswith(nonce))
                require_owned(stored.name == "Explicit UUID-owned synthetic Phase 9 concurrency store")
            for name, user in users.items():
                require_owned(connection.scalar(select(User.email).where(User.id == user.id)) == emails[name])
                expected = stores[1].id if name == "foreign" else stores[0].id
                require_owned(connection.scalars(select(StoreMembership.store_id).where(StoreMembership.user_id == user.id)).all() == [expected])
            require_owned(set(connection.scalars(select(StoreMembership.user_id).where(StoreMembership.store_id.in_(store_ids)))) == user_ids)
            captured = {}
            for table in Base.metadata.sorted_tables:
                if "store_id" not in table.c:
                    continue
                rows = list(connection.execute(select(table).where(table.c.store_id.in_(store_ids))).mappings())
                if table.name in original_ids:
                    require_owned({row["id"] for row in rows} == original_ids[table.name])
                if table.name.startswith("ml_"):
                    require_owned(not rows)  # No quality operation may write ML state.
                for row in rows:
                    for actor in ("created_by_user_id", "actor_user_id", "user_id"):
                        if actor in row and row[actor] is not None:
                            require_owned(row[actor] in user_ids)
                    if table.name == "products":
                        require_owned(row["sku"] == "P9-CONCURRENT-MILK")
                    if table.name == "dataset_imports":
                        require_owned(row["original_filename"] == "phase9-synthetic.csv")
                captured[table.name] = [(row["id"], row["store_id"]) for row in rows]
            # Every predicate below names an individually captured primary key
            # plus store. No broad store/name/TEST/DEMO deletion is permitted.
            for table in reversed(Base.metadata.sorted_tables):
                for row_id, store_id in captured.get(table.name, []):
                    changed = connection.execute(delete(table).where(table.c.id == row_id, table.c.store_id == store_id))
                    require_owned(changed.rowcount == 1)
            for store, code in zip(stores, codes, strict=True):
                require_owned(connection.execute(delete(Store).where(Store.id == store.id, Store.code == code)).rowcount == 1)
            for name, user in users.items():
                require_owned(connection.execute(delete(User).where(User.id == user.id, User.email == emails[name])).rowcount == 1)


def race(world, commands):
    barrier = Barrier(len(commands))

    def dispatch(command):
        method, path, headers, body = command
        with TestClient(world.app) as client:
            barrier.wait(timeout=30)
            response = client.request(method, path, headers=headers, json=body)
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        return list(pool.map(dispatch, commands))


def review_command(world, body, *, second_admin=False):
    return "POST", f"{PREFIX}/days/{world.day}/review", world.admin2_headers if second_admin else world.admin_headers, body


def events(world, model):
    with Session(world.engine) as session:
        return list(session.scalars(select(model).where(model.store_id == world.auth.store.id)))


def test_two_independent_sessions_same_review_key_commit_one_identical_audit(concurrent_quality_world):
    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w)
        body = review_payload(client, w, [registered])
    result = race(w, [review_command(w, body), review_command(w, body)])
    assert sorted(status for status, _ in result) == [200, 201], result
    assert result[0][1] == result[1][1]
    assert len(events(w, SalesDayCoverageEvent)) == 1


def test_same_review_key_different_payload_cannot_create_conflicting_events(concurrent_quality_world):
    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w)
        body = review_payload(client, w, [registered])
    result = race(w, [review_command(w, body), review_command(w, body | {"reason": "Different explicit fixture reason"}, second_admin=True)])
    assert sorted(status for status, _ in result) == [201, 409], result
    assert len(events(w, SalesDayCoverageEvent)) == 1


def test_two_admins_new_intents_same_review_version_have_one_winner(concurrent_quality_world):
    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w)
        body = review_payload(client, w, [registered])
    changed = body | {"idempotency_key": f"p9-{uuid4().hex}", "reason": "Second administrator explicit review"}
    result = race(w, [review_command(w, body), review_command(w, changed, second_admin=True)])
    assert sorted(status for status, _ in result) == [201, 409], result
    assert len(events(w, SalesDayCoverageEvent)) == 1


def test_review_racing_real_pos_write_is_conflicted_or_immediately_stale(concurrent_quality_world, monkeypatch):
    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w)
        receive(client, w, quantity="10.000")
        body = review_payload(client, w, [registered])
    with monkeypatch.context() as clock:
        clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
        # Review INCOMPLETE avoids the fixture clock making the day current.
        body = body | {"status": "INCOMPLETE", "all_required_sources_accounted": False}
        result = race(w, [review_command(w, body), ("POST", "/api/pos/sales", w.cashier_headers, sale_payload(w))])
    assert result[1][0] == 201 and result[0][0] in {201, 409}, result
    with TestClient(w.app) as client:
        detail = day_detail(client, w)
    if result[0][0] == 201:
        assert detail["effective_status"] == "STALE"
        assert len(events(w, SalesDayCoverageEvent)) == 1
    else:
        assert detail["version"] == 0 and not events(w, SalesDayCoverageEvent)


def test_review_racing_real_two_stage_import_is_conflicted_or_stale(concurrent_quality_world):
    from data_quality_helpers import upload_history

    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w, system="LEGACY_HTTP", kind="IMPORTED_HISTORY")
        staged = upload_history(client, w, confirm=False)
        body = review_payload(client, w, [registered])
    result = race(w, [review_command(w, body), ("POST", f"/api/imports/{staged['id']}/confirm", w.admin_headers, {"revision": staged["revision"]})])
    assert result[1][0] == 200 and result[0][0] in {201, 409}, result
    with TestClient(w.app) as client:
        detail = day_detail(client, w)
    if result[0][0] == 201:
        assert detail["effective_status"] == "STALE"
    else:
        assert detail["version"] == 0


def test_independent_overlapping_admin_resolutions_cannot_overwrite_active_version(concurrent_quality_world, monkeypatch):
    from data_quality_helpers import upload_history

    w = concurrent_quality_world
    with TestClient(w.app) as client:
        source(client, w)
        source(client, w, system="LEGACY_HTTP", kind="IMPORTED_HISTORY")
        with monkeypatch.context() as clock:
            clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
            receive(client, w, quantity="10.000")
            response = client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
            assert response.status_code == 201, response.text
        upload_history(client, w)
        scan(client, w)
        case = candidates(client, w)["items"][0]
        fingerprint = request(client, w, "GET", "/reconciliation", params=period(w))["source_fingerprint"]
    body = intent(expected_version=case["version"], source_fingerprint=fingerprint,
                  decision="DUPLICATE_EXCLUDE_IMPORTED", evidence_reference="fixture://synthetic-line-proof")
    other = body | {"idempotency_key": f"p9-{uuid4().hex}", "decision": "DISTINCT"}
    path = f"{PREFIX}/overlaps/{case['case_id']}/resolve"
    result = race(w, [("POST", path, w.admin_headers, body), ("POST", path, w.admin2_headers, other)])
    assert sorted(status for status, _ in result) == [201, 409], result
    assert len(events(w, SalesOverlapResolution)) == 1


@pytest.mark.parametrize("writer_kind", ["POS", "IMPORT"])
def test_source_committed_after_auth_but_before_review_lock_requires_fresh_fingerprint(concurrent_quality_world, monkeypatch, writer_kind):
    """Schedule real commits across auth's RR snapshot, not just thread starts.

    Only the review lock entry is paused. All authorization, source reads,
    operational writes, SQL locks and commits execute against actual MySQL.
    """
    from data_quality_helpers import upload_history

    from app.services import data_quality

    w = concurrent_quality_world
    with TestClient(w.app) as client:
        registered = source(client, w, **({"system": "LEGACY_HTTP", "kind": "IMPORTED_HISTORY"} if writer_kind == "IMPORT" else {}))
        if writer_kind == "POS":
            receive(client, w, quantity="10.000")
        staged = upload_history(client, w, confirm=False) if writer_kind == "IMPORT" else None
        body = review_payload(client, w, [registered], status="INCOMPLETE", all_required_sources_accounted=False)
    reached, resume = Event(), Event()
    original_write, original_lock = data_quality._write, inventory._lock_store

    def marked_write(session, *args, **kwargs):
        session.info["phase9_review_fixture"] = True
        return original_write(session, *args, **kwargs)

    def paused_lock(session, store_id):
        if session.info.get("phase9_review_fixture"):
            reached.set()
            if not resume.wait(timeout=30):
                raise RuntimeError("Synthetic review scheduling timed out safely")
        return original_lock(session, store_id)

    monkeypatch.setattr(data_quality, "_write", marked_write)
    monkeypatch.setattr(inventory, "_lock_store", paused_lock)

    def reviewing():
        with TestClient(w.app) as client:
            response = client.post(f"{PREFIX}/days/{w.day}/review", headers=w.admin_headers, json=body)
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reviewing)
        try:
            assert reached.wait(timeout=20)
            with TestClient(w.app) as client:
                if writer_kind == "POS":
                    with monkeypatch.context() as clock:
                        clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
                        written = client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
                    assert written.status_code == 201, written.text
                else:
                    written = client.post(f"/api/imports/{staged['id']}/confirm", headers=w.admin_headers, json={"revision": staged["revision"]})
                    assert written.status_code == 200, written.text
        finally:
            resume.set()
        status, response = pending.result(timeout=30)
    assert status == 409 and response["code"] == "SOURCE_STALE", (status, response)
    assert not events(w, SalesDayCoverageEvent)
