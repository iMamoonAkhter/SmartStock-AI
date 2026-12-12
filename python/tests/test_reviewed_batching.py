"""Native-equivalent Phase 10 batching against committed UUID-owned MySQL facts.

Native sources always remain TEST. Every test owns an isolated store, catalog
and actors; cleanup first proves ownership and removes individual captured IDs.
The untouched Phase 9 collector/day helper is the semantic reference.
"""

import hashlib
import json
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from data_quality_helpers import upload_history
from fastapi.testclient import TestClient
from pos_helpers import PosWorld, authorization, post_return, post_sale, receive
from pymysql.err import OperationalError as MySQLOperationalError
from reviewed_helpers import assessment_payload, seed_imported_history
from sqlalchemy import delete, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_data_quality import intent, request, review, source

from app.core.database import Base, get_database_engine, get_database_session
from app.main import create_app
from app.ml import reviewed_data
from app.ml.data import canonical_json
from app.models import (
    Category,
    Product,
    Role,
    StockMovement,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.models.data_quality import SalesDayCoverage, SalesSource
from app.services import data_quality as quality
from app.services import inventory

pytestmark = pytest.mark.integration


def require_owned(condition):
    if not condition:
        raise RuntimeError("Phase 10 batching fixture ownership uncertain; all records retained.")


@pytest.fixture
def batching_world(auth_settings):
    engine, nonce = get_database_engine(), uuid4().hex
    code = f"P10-BATCH-{nonce}"
    emails = {name: f"p10-batch-{name}-{nonce}@example.test" for name in ("admin", "cashier")}
    skus = {f"P10-BATCH-{nonce[:16]}-{index}" for index in (1, 2)}
    original, app = {}, None
    try:
        # Install the ownership finalizer before the first write. Flush and
        # capture every principal/catalog ID before the single setup COMMIT,
        # whose acknowledgement can be lost after it becomes durable.
        with Session(engine, expire_on_commit=False) as session:
            store = Store(code=code, name="Explicit UUID-owned SYNTHETIC Phase 10 batching store", timezone="Asia/Karachi")
            users = {name: User(full_name=f"SYNTHETIC batching {name}", email=email,
                                password_hash="not-a-login-credential") for name, email in emails.items()}
            session.add_all([store, *users.values()])
            session.flush()
            original.update(stores={store.id}, users={user.id for user in users.values()})
            memberships = [StoreMembership(store_id=store.id, user_id=user.id,
                                           role=Role.ADMIN if name == "admin" else Role.CASHIER)
                           for name, user in users.items()]
            category = Category(store_id=store.id, name=f"SYNTHETIC batching category {nonce}")
            supplier = Supplier(store_id=store.id, name=f"SYNTHETIC batching supplier {nonce}")
            session.add_all([category, supplier, *memberships])
            session.flush()
            original.update(categories={category.id}, suppliers={supplier.id},
                            store_memberships={member.id for member in memberships})
            products = [Product(store_id=store.id, category_id=category.id,
                                name=f"SYNTHETIC batching product {index}", sku=sku, unit="litre",
                                selling_price=Decimal("10.01"), purchase_price=Decimal("5.00"))
                        for index, sku in enumerate(sorted(skus), start=1)]
            session.add_all(products)
            session.flush()
            original["products"] = {product.id for product in products}
            session.commit()
            w = PosWorld(engine=engine, nonce=nonce, milk=products[0], bread=products[1], supplier=supplier,
                         auth=SimpleNamespace(store=store, admin=users["admin"], cashier=users["cashier"]),
                         admin_headers=authorization(users["admin"], store),
                         cashier_headers=authorization(users["cashier"], store), today=inventory.local_date(store))
            w.day = w.today - timedelta(days=3)
            w.reviewed_end = w.today - timedelta(days=1)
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
        yield w
    finally:
        if app is not None:
            app.dependency_overrides.clear()
        # Never retry an uncertain COMMIT. A fresh checkout resolves persisted
        # exact UUID identities before any captured row can be deleted.
        _cleanup_batching_fixture(engine, nonce, code, emails, skus, original)


def _cleanup_batching_fixture(engine, nonce, code, emails, skus, original):
    with engine.begin() as connection:
        stored = connection.execute(select(Store.id, Store.code, Store.name).where(Store.code == code)).one_or_none()
        user_rows = connection.execute(select(User.id, User.email).where(User.email.in_(emails.values()))).all()
        if stored is None and not user_rows:
            return  # The setup transaction was not durable.
        require_owned(stored is not None and {stored.id} == original.get("stores"))
        store_id = stored.id
        require_owned(stored.code == code and code.endswith(nonce)
                      and stored.name == "Explicit UUID-owned SYNTHETIC Phase 10 batching store")
        user_ids = {row.id for row in user_rows}
        require_owned(user_ids == original.get("users") and {row.email for row in user_rows} == set(emails.values()))
        for user in user_rows:
            require_owned(connection.scalars(select(StoreMembership.store_id).where(
                StoreMembership.user_id == user.id)).all() == [store_id])
        require_owned(set(connection.scalars(select(StoreMembership.user_id).where(
            StoreMembership.store_id == store_id))) == user_ids)
        captured = {}
        for table in Base.metadata.sorted_tables:
            if "store_id" not in table.c:
                continue
            rows = list(connection.execute(select(table).where(table.c.store_id == store_id)).mappings())
            if table.name in original:
                require_owned({row["id"] for row in rows} == original[table.name])
            if table.name.startswith("ml_"):
                require_owned(not rows)  # Read-only assembly never creates ML metadata.
            for row in rows:
                for actor in ("created_by_user_id", "actor_user_id", "user_id"):
                    if row.get(actor) is not None:
                        require_owned(row[actor] in user_ids)
                if table.name == "products":
                    require_owned(row["sku"] in skus)
                if table.name == "dataset_imports":
                    require_owned(row["original_filename"] == "phase9-synthetic.csv"
                                  or row["original_filename"].startswith("explicit-synthetic-phase10-"))
                if table.name == "historical_sales":
                    require_owned(row["source_system"] == "PHASE10_TEST_EXPORT"
                                  and row["invoice_number"].startswith("SYNTHETIC-"))
                if table.name == "sales_source_registry":
                    require_owned(row["classification"] == "TEST")
            captured[table.name] = [(row["id"], row["store_id"]) for row in rows]
        for table in reversed(Base.metadata.sorted_tables):
            for row_id, owned_store_id in captured.get(table.name, []):
                require_owned(connection.execute(delete(table).where(
                    table.c.id == row_id, table.c.store_id == owned_store_id)).rowcount == 1)
        require_owned(connection.execute(delete(Store).where(Store.id == store_id, Store.code == code)).rowcount == 1)
        for user in user_rows:
            require_owned(connection.execute(delete(User).where(User.id == user.id, User.email == user.email)).rowcount == 1)


@pytest.mark.parametrize("commit_durable", [False, True])
def test_batching_setup_lost_commit_ack_preserves_original_rows_and_cleans_exact_ids(auth_settings, monkeypatch, commit_durable):
    """Exercise the finalizer even when setup raises before its fixture yield."""
    engine, original_commit = get_database_engine(), Session.commit
    captured, attempts = {}, []

    def fingerprints():
        result = {}
        with engine.connect() as connection:
            for table in Base.metadata.sorted_tables:
                rows = [dict(row) for row in connection.execute(select(table).order_by(*table.primary_key.columns)).mappings()]
                encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode()
                result[table.name] = (len(rows), hashlib.sha256(encoded).hexdigest())
        return result

    before = fingerprints()

    def lose_commit_ack(session):
        attempts.append(session)
        for item in session.identity_map.values():
            if isinstance(item, (Store, User, StoreMembership, Category, Supplier, Product)):
                captured.setdefault(item.__tablename__, set()).add(item.id)
        assert {name: len(ids) for name, ids in captured.items()} == {
            "stores": 1, "users": 2, "store_memberships": 2, "categories": 1,
            "suppliers": 1, "products": 2}
        if commit_durable:
            original_commit(session)
        session.invalidate()
        raise OperationalError("COMMIT", None, MySQLOperationalError(2013, "Explicit SYNTHETIC lost setup commit acknowledgement"))

    with monkeypatch.context() as failure:
        failure.setattr(Session, "commit", lose_commit_ack)
        fixture = batching_world.__wrapped__(auth_settings)
        with pytest.raises(OperationalError) as caught:
            next(fixture)
    assert caught.value.orig.args[0] == 2013
    assert len(attempts) == 1  # An uncertain COMMIT is never blindly retried.
    assert fingerprints() == before
    with engine.connect() as connection:
        for name, identifiers in captured.items():
            table = Base.metadata.tables[name]
            assert list(connection.scalars(select(table.c.id).where(table.c.id.in_(identifiers)))) == []


@pytest.fixture
def committed_mixed_days(batching_world, monkeypatch):
    w, start = batching_world, batching_world.day
    original_local_date = inventory.local_date
    with TestClient(w.app) as client:
        registered = [source(client, w), source(client, w, system="PHASE10_TEST_EXPORT", kind="IMPORTED_HISTORY")]
        source(client, w, system="UNUSED_TEST_EXPORT", kind="IMPORTED_HISTORY", enabled=False, required_daily=False)
        with monkeypatch.context() as clock:
            clock.setattr(inventory, "local_date", lambda store, now=None: start if now is None else original_local_date(store, now))
            receive(client, w, quantity="100.000")
            first_sale = post_sale(client, w, quantity="1.125")
        with monkeypatch.context() as clock:
            clock.setattr(inventory, "local_date", lambda store, now=None: start + timedelta(days=1) if now is None else original_local_date(store, now))
            post_sale(client, w, quantity="2.125")
            post_return(client, w, first_sale, quantity="0.125", restock=False, condition="DAMAGED")
        upload_history(client, w, source="PHASE10_TEST_EXPORT", day=start, quantity="1.125")
        upload_history(client, w, source="PHASE10_TEST_EXPORT", day=start + timedelta(days=1), quantity="2.125")

        # Only exact fixture-owned movement objects are edited, before coverage.
        # 00:05 Karachi is the preceding UTC date: a UTC slice must fail parity.
        with Session(w.engine, expire_on_commit=False) as session:
            movements = list(session.scalars(select(StockMovement).where(
                StockMovement.store_id == w.auth.store.id).order_by(StockMovement.id)))
            require_owned(bool(movements) and all(row.store_id == w.auth.store.id for row in movements))
            zone, sale_index = inventory.store_zone(w.auth.store), 0
            for row in movements:
                day = start - timedelta(days=1)
                if row.movement_type == "SALE":
                    day = start + timedelta(days=sale_index)
                    sale_index += 1
                row.created_at = datetime.combine(day, time(0, 5), zone).astimezone(UTC).replace(tzinfo=None)
            session.commit()

        for offset in (0, 1):
            chosen = start + timedelta(days=offset)
            bounds = {"date_from": chosen.isoformat(), "date_to": chosen.isoformat()}
            reconciled = request(client, w, "GET", "/reconciliation", params=bounds)
            request(client, w, "POST", "/overlaps/scan", expected=201,
                    body=intent(**bounds, source_fingerprint=reconciled["source_fingerprint"]))
            cases = request(client, w, "GET", "/overlaps", params=bounds)["items"]
            assert len(cases) == 1
            reconciled = request(client, w, "GET", "/reconciliation", params=bounds)
            request(client, w, "POST", f"/overlaps/{cases[0]['case_id']}/resolve", expected=201,
                    body=intent(expected_version=cases[0]["version"],
                                source_fingerprint=reconciled["source_fingerprint"],
                                decision="DUPLICATE_EXCLUDE_IMPORTED" if offset == 0 else "DISTINCT",
                                evidence_reference="fixture://explicit-synthetic-projection-equivalence"))
            review(client, w, registered, day=chosen)
    w.projection_start, w.projection_end = start, start + timedelta(days=2)
    return w


def test_projected_native_days_keep_exact_fingerprints_lineage_and_review(committed_mixed_days):
    w = committed_mixed_days
    reader = SimpleNamespace(store=w.auth.store)
    with Session(w.engine) as session:
        block = quality._collect(session, reader, w.projection_start, w.projection_end)
        coverage = {row.local_date: row for row in session.scalars(select(SalesDayCoverage).where(
            SalesDayCoverage.store_id == w.auth.store.id,
            SalesDayCoverage.local_date.between(w.projection_start, w.projection_end)))}
        assert len(block["products"]) == 2 and len(block["sources"]) == 3
        assert min(block["first"].values()).date() < w.projection_start
        assert len(coverage) == 2  # Missing third-day coverage must stay UNKNOWN.
        for day in quality._range(w.projection_start, w.projection_end):
            projected = reviewed_data._day_snapshot(block, day)
            native = quality._collect(session, reader, day, day)
            assert projected["source_fingerprint"] == native["source_fingerprint"]
            assert projected["policy_fingerprint"] == native["policy_fingerprint"]
            assert projected["candidates"] == native["candidates"]
            assert canonical_json(reviewed_data._day_review(projected, coverage.get(day))) == canonical_json(
                quality._day(session, reader, day, native, events=False))
            for key in ("imports", "products", "movements", "sources", "cases", "resolutions"):
                assert [row.id for row in projected[key]] == [row.id for row in native[key]]
            assert projected["first"] == native["first"]
            for key in ("pos", "returns"):
                assert [(row.id, parent.id) for row, parent in projected[key]] == [(row.id, parent.id) for row, parent in native[key]]
            if day == w.projection_start:
                assert len(projected["movements"]) == 1 and projected["pos"][0][0].quantity == Decimal("1.125")
            if day == w.projection_start + timedelta(days=1):
                assert projected["returns"][0][0].quantity == Decimal("0.125")


@pytest.mark.parametrize("change", ["coverage_fingerprint", "closed_day", "source_policy", "catalog_identity"])
def test_projected_review_keeps_stale_closed_and_global_metadata_semantics(committed_mixed_days, change):
    w = committed_mixed_days
    reader = SimpleNamespace(store=w.auth.store)
    with Session(w.engine, expire_on_commit=False) as session:
        row = session.scalar(select(SalesDayCoverage).where(
            SalesDayCoverage.store_id == w.auth.store.id, SalesDayCoverage.local_date == w.projection_start))
        assert row is not None
        if change == "coverage_fingerprint":
            row.source_fingerprint = "0" * 64
        elif change == "closed_day":
            row.evidence = {**row.evidence, "store_open": False}
        elif change == "source_policy":
            registry = session.scalar(select(SalesSource).where(
                SalesSource.store_id == w.auth.store.id, SalesSource.source_system == "UNUSED_TEST_EXPORT"))
            registry.label = "Changed explicit SYNTHETIC fixture policy"
            registry.version += 1
        else:
            # This product has no facts, but native fingerprints include the
            # complete bounded current-store catalog and must still go stale.
            session.get(Product, w.bread.id).unit = "kg"
        session.commit()
        block = quality._collect(session, reader, w.projection_start, w.projection_end)
        projected = reviewed_data._day_snapshot(block, w.projection_start)
        actual = reviewed_data._day_review(projected, row)
        expected = quality._day(session, reader, w.projection_start, events=False)
        assert canonical_json(actual) == canonical_json(expected)
        assert actual["effective_status"] == ("VERIFIED_COMPLETE" if change == "closed_day" else "STALE")
        if change == "closed_day":
            assert any("Closed store day" in warning for warning in actual["warnings"])


def test_140_day_280_cell_assembly_matches_native_day_reference_with_bounded_sql(batching_world, monkeypatch, record_testsuite_property):
    w = batching_world
    with TestClient(w.app) as client:
        registered = source(client, w, system="PHASE10_TEST_EXPORT", kind="IMPORTED_HISTORY")
    with Session(w.engine, expire_on_commit=False) as session:
        w.session = session
        seed_imported_history(w, days=140, products=[w.milk, w.bread])
    selection = assessment_payload(w, [registered["id"]], days=140, products=[w.milk, w.bread])
    selection = {key: value for key, value in selection.items() if key not in {"idempotency_key", "reason"}}
    queries = []

    def record_select(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement.lower())

    with Session(w.engine) as session:
        # Materialize Store before measurement, just as admission already does.
        store = session.get(Store, w.auth.store.id)
        event.listen(w.engine, "before_cursor_execute", record_select)
        try:
            actual = reviewed_data.assemble_reviewed(session, store, selection)
        finally:
            event.remove(w.engine, "before_cursor_execute", record_select)
        assert actual["counts"]["cells"] == 280 and actual["counts"]["blocks"] == 5
        record_testsuite_property("phase10_reviewed_batching_select_count", len(queries))
        record_testsuite_property("phase10_reviewed_batching_coverage_select_count",
                                  sum("from sales_day_coverage" in sql for sql in queries))
        record_testsuite_property("phase10_reviewed_batching_manifest_hash", actual["manifest_hash"])
        assert len(queries) <= 57, {"selects": len(queries), "maximum": 57}
        assert sum("from sales_day_coverage" in sql for sql in queries) == 5

        # Reuse the unchanged native per-day collector and reader to reproduce
        # the original pre-batching semantic path inside the same SQL snapshot.
        reader = SimpleNamespace(store=store)
        with monkeypatch.context() as reference:
            reference.setattr(reviewed_data, "_day_snapshot", lambda _block, day: quality._collect(session, reader, day, day))
            reference.setattr(reviewed_data, "_day_review", lambda data, _coverage: quality._day(
                session, reader, data["start"], data, events=False))
            expected = reviewed_data.assemble_reviewed(session, store, selection)
        assert canonical_json(actual) == canonical_json(expected)
        assert actual["manifest_hash"] == expected["manifest_hash"]
        assert all(block["block_hash"] == reviewed_data.block_checksum(block) for block in actual["blocks"])
        assert all(item["classification"] == "TEST" for item in actual["sources"])
        assert not actual["eligibility"]["can_train"]
