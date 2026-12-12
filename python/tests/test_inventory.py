"""Real MySQL inventory contracts, audit invariants and concurrent transactions.

Most requests run inside the existing rollback-only fixture. The concurrency
fixture commits only UUID-owned verification records and removes only those
exact records, in foreign-key order, after independent transactions finish.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select
from sqlalchemy.orm import Session

from app.core.database import Base, get_database_engine, get_database_session
from app.core.security import issue_access_token
from app.main import create_app
from app.models import (
    Category,
    InventoryBatch,
    Product,
    Role,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockReceiptItem,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.services import inventory
from app.services.auth import AuthContext

pytestmark = pytest.mark.integration


@pytest.fixture
def inventory_world(auth_world):
    w = auth_world
    local = Category(store_id=w.store.id, name="Inventory dairy")
    foreign = Category(store_id=w.other_store.id, name="Inventory dairy")
    supplier = Supplier(store_id=w.store.id, name="Inventory supplier")
    disabled_supplier = Supplier(store_id=w.store.id, name="Disabled supplier", is_active=False)
    foreign_supplier = Supplier(store_id=w.other_store.id, name="Foreign supplier")
    w.session.add_all([local, foreign, supplier, disabled_supplier, foreign_supplier])
    w.session.flush()
    milk = Product(store_id=w.store.id, category_id=local.id, name="Inventory milk", sku="INV-MILK", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"), minimum_stock=Decimal("10.000"))
    bread = Product(store_id=w.store.id, category_id=local.id, name="Inventory bread", sku="INV-BREAD", purchase_price=Decimal("100.00"), selling_price=Decimal("120.00"), minimum_stock=Decimal("5.000"))
    disabled = Product(store_id=w.store.id, category_id=local.id, name="Disabled product", sku="INV-DISABLED", purchase_price=Decimal("1.00"), selling_price=Decimal("2.00"), is_active=False)
    foreign_product = Product(store_id=w.other_store.id, category_id=foreign.id, name="Foreign milk", sku="INV-MILK", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"))
    w.session.add_all([milk, bread, disabled, foreign_product])
    w.session.flush()
    # Release only this Session's savepoint; auth_database still owns the outer
    # transaction and rolls every fixture row back. Failed API writes must not
    # erase fixture identities when their own transaction is rolled back.
    w.session.commit()
    return SimpleNamespace(auth=w, session=w.session, category=local, supplier=supplier, disabled_supplier=disabled_supplier, foreign_supplier=foreign_supplier, milk=milk, bread=bread, disabled_product=disabled, foreign_product=foreign_product)


def receipt_payload(w, **changes):
    return {
        "supplier_id": w.supplier.id,
        "supplier_invoice_number": "INV-2026-001",
        "idempotency_key": f"receipt-{uuid4().hex}",
        "items": [{"product_id": w.milk.id, "quantity_received": "50.000", "purchase_cost": "255.25", "batch_number": "MILK-B-101", "expiry_date": "2099-11-20"}],
    } | changes


def adjustment_payload(w, **changes):
    return {"product_id": w.milk.id, "quantity_change": "-5.000", "movement_type": "DAMAGE", "reason": "Damaged packaging during count", "idempotency_key": f"adjustment-{uuid4().hex}"} | changes


def receive(client, w, headers, **changes):
    response = client.post("/api/inventory/receipts", headers=headers, json=receipt_payload(w, **changes))
    assert response.status_code == 201, response.text
    return response.json()


def stock(client, w, headers, product=None):
    response = client.get(f"/api/inventory/products/{(product or w.milk).id}/stock", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def assert_page(response, total, *, page=1, page_size=20):
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == total
    assert body["page"] == page and body["page_size"] == page_size
    assert body["total_pages"] == (total + page_size - 1) // page_size
    return body["items"]


def owned_count(w, model):
    return w.session.scalar(select(func.count()).select_from(model).where(model.store_id == w.auth.store.id))


def test_single_receipt_persists_decimal_cost_batch_and_traceable_movement(auth_client, inventory_world, admin_headers):
    w = inventory_world
    row = receive(auth_client, w, admin_headers)
    assert row["store_id"] == w.auth.store.id and row["supplier_id"] == w.supplier.id
    assert row["created_by_user_id"] == w.auth.admin.id
    assert row["total_cost"] == "12762.50"
    assert len(row["items"]) == 1
    item = row["items"][0]
    assert item["quantity_received"] == "50.000" and item["purchase_cost"] == "255.25"
    batch = w.session.get(InventoryBatch, item["batch_id"])
    assert batch.remaining_quantity == batch.received_quantity == Decimal("50.000")
    assert batch.batch_number == "MILK-B-101" and batch.expiry_date == date(2099, 11, 20)
    movement = w.session.get(StockMovement, item["movement_id"])
    assert movement.quantity_change == Decimal("50.000") and movement.movement_type == "RECEIPT"
    assert movement.store_id == w.auth.store.id and movement.product_id == w.milk.id and movement.batch_id == batch.id
    assert movement.created_by_user_id == w.auth.admin.id
    assert movement.reference_id and movement.reference_type
    assert w.session.get(Product, w.milk.id).purchase_price == Decimal("250.00")
    detail = auth_client.get(f"/api/inventory/receipts/{row['id']}", headers=admin_headers)
    assert detail.status_code == 200 and detail.json() == row


def test_multi_item_receipt_and_fractional_line_total_rounding(auth_client, inventory_world, admin_headers):
    w = inventory_world
    payload = receipt_payload(w)
    payload["items"][0].update(quantity_received="0.125", purchase_cost="1.25")
    payload["items"].append({"product_id": w.bread.id, "quantity_received": "12.500", "purchase_cost": "100.05", "batch_number": "BREAD-1", "expiry_date": None})
    response = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert response.status_code == 201, response.text
    row = response.json()
    assert len(row["items"]) == 2 and row["total_cost"] == "1250.79"
    assert {item["line_total"] for item in row["items"]} == {"0.16", "1250.63"}
    assert owned_count(w, StockReceipt) == 1 and owned_count(w, InventoryBatch) == 2
    assert owned_count(w, StockMovement) == 2


@pytest.mark.parametrize("field,value", [
    ("quantity_received", "0"), ("quantity_received", "-1"), ("quantity_received", "0.0001"),
    ("quantity_received", "100000000000"), ("quantity_received", 1.25), ("quantity_received", True),
    ("quantity_received", "NaN"), ("quantity_received", "1e2"),
    ("purchase_cost", "-0.01"), ("purchase_cost", "1.001"), ("purchase_cost", "10000000000"),
    ("purchase_cost", 0.25), ("purchase_cost", False), ("purchase_cost", "Infinity"),
    ("expiry_date", "2026-02-30"), ("expiry_date", "2026-01-01T00:00:00Z"),
    ("expiry_date", 1790000000), ("expiry_date", True), ("batch_number", "x" * 101),
])
def test_invalid_receipt_line_inputs_rejected_without_partial_inventory(auth_client, inventory_world, admin_headers, field, value):
    w = inventory_world
    payload = receipt_payload(w)
    payload["items"][0][field] = value
    response = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert response.status_code == 422, response.text
    for model in (StockReceipt, InventoryBatch, StockMovement):
        assert owned_count(w, model) == 0


@pytest.mark.parametrize("reference", ["missing_product", "foreign_product", "disabled_product", "missing_supplier", "foreign_supplier", "disabled_supplier"])
def test_receiving_references_are_current_store_and_eligible(auth_client, inventory_world, admin_headers, reference):
    w = inventory_world
    payload = receipt_payload(w)
    if "product" in reference:
        payload["items"][0]["product_id"] = 2147483647 if reference == "missing_product" else getattr(w, reference).id
    else:
        payload["supplier_id"] = 2147483647 if reference == "missing_supplier" else getattr(w, reference).id
    response = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert response.status_code == (422 if reference.startswith("disabled") else 404), response.text
    assert owned_count(w, InventoryBatch) == 0


def test_invalid_second_item_rolls_back_entire_receipt_and_reusable_key(auth_client, inventory_world, admin_headers):
    w = inventory_world
    payload = receipt_payload(w)
    payload["items"].append({"product_id": w.foreign_product.id, "quantity_received": "5", "purchase_cost": "100.00"})
    rejected = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert rejected.status_code == 404, rejected.text
    for model in (StockReceipt, InventoryBatch, StockMovement):
        assert owned_count(w, model) == 0
    payload["items"][1]["product_id"] = w.bread.id
    assert auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload).status_code == 201
    assert owned_count(w, InventoryBatch) == 2


def test_same_key_semantically_same_payload_replays_original_and_different_payload_conflicts(auth_client, inventory_world, admin_headers):
    w = inventory_world
    payload = receipt_payload(w)
    first = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert first.status_code == 201, first.text
    payload["items"][0]["quantity_received"] = "50"
    second = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert second.status_code == 201 and second.json() == first.json()
    payload["items"][0]["purchase_cost"] = "255.26"
    conflict = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert conflict.status_code == 409, conflict.text
    assert owned_count(w, StockReceipt) == owned_count(w, StockMovement) == 1
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "50.000"


def test_receipt_item_order_is_semantic_and_different_receipts_never_merge_batches(auth_client, inventory_world, admin_headers):
    w = inventory_world
    payload = receipt_payload(w)
    payload["items"].append({"product_id": w.bread.id, "quantity_received": "10", "purchase_cost": "100.00"})
    first = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert first.status_code == 201, first.text
    payload["items"].reverse()
    replay = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert replay.status_code == 201 and replay.json() == first.json()
    payload["idempotency_key"] = f"receipt-{uuid4().hex}"
    assert auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload).status_code == 201
    assert owned_count(w, InventoryBatch) == 4


def test_duplicate_identical_lines_rejected_but_same_product_distinct_batches_allowed(auth_client, inventory_world, admin_headers):
    w = inventory_world
    payload = receipt_payload(w)
    payload["items"].append(dict(payload["items"][0]))
    duplicate = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert duplicate.status_code == 422, duplicate.text
    payload["items"][1]["batch_number"] = "MILK-B-102"
    accepted = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    assert accepted.status_code == 201 and len(accepted.json()["items"]) == 2


@pytest.mark.parametrize("extra", [{"store_id": 1}, {"created_by_user_id": 1}])
def test_receipt_cannot_override_owner_or_actor(auth_client, inventory_world, admin_headers, extra):
    response = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=receipt_payload(inventory_world) | extra)
    assert response.status_code == 422, response.text


def test_stock_zero_not_initialized_and_no_fabricated_batches(auth_client, inventory_world, admin_headers):
    w = inventory_world
    row = stock(auth_client, w, admin_headers)
    assert row["on_hand_stock"] == row["sellable_stock"] == row["expired_stock"] == "0.000"
    assert row["status"] == "NOT_INITIALIZED" and row["is_out_of_stock"] is True
    assert row["inventory_initialized"] is False
    assert owned_count(w, InventoryBatch) == owned_count(w, StockMovement) == 0


def test_stock_totals_expiry_today_and_low_stock_threshold_use_store_local_date(auth_client, inventory_world, admin_headers, monkeypatch):
    w = inventory_world
    # 19:30 UTC is already the next local day in Karachi.
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 11, 1, 19, 30))
    assert inventory.local_date(w.auth.store) == date(2026, 11, 2)
    for batch_number, expiry, quantity in [("EXPIRED", "2026-11-01", "3"), ("TODAY", "2026-11-02", "4"), ("NO-EXPIRY", None, "6")]:
        payload = receipt_payload(w)
        payload["items"][0].update(batch_number=batch_number, expiry_date=expiry, quantity_received=quantity)
        assert auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload).status_code == 201
    row = stock(auth_client, w, admin_headers)
    assert row["on_hand_stock"] == "13.000" and row["expired_stock"] == "3.000" and row["sellable_stock"] == "10.000"
    assert row["status"] == "LOW_STOCK" and row["inventory_initialized"] is True
    assert owned_count(w, InventoryBatch) == 3  # expiry does not destroy physical stock


def test_local_date_honors_different_timezones_and_safe_default(inventory_world):
    store = inventory_world.auth.store
    instant = datetime(2026, 11, 1, 1, 30, tzinfo=UTC)
    store.timezone = "America/New_York"
    assert inventory.local_date(store, now=instant) == date(2026, 10, 31)
    store.timezone = "Asia/Karachi"
    assert inventory.local_date(store, now=instant) == date(2026, 11, 1)
    store.timezone = "not/a_timezone"
    assert inventory.local_date(store, now=instant) == date(2026, 11, 1)
    store.timezone = "/absolute/invalid/zone"
    assert inventory.local_date(store, now=instant) == date(2026, 11, 1)


def test_damage_decreases_selected_batch_preserves_original_received_and_records_reason(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    batch_id = receipt["items"][0]["batch_id"]
    payload = adjustment_payload(w, batch_id=batch_id, reference_note="COUNT-2026-001")
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert response.status_code == 201, response.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "45.000"
    batch = w.session.get(InventoryBatch, batch_id)
    assert batch.received_quantity == Decimal("50.000") and batch.remaining_quantity == Decimal("45.000")
    movements = w.session.scalars(select(StockMovement).where(StockMovement.store_id == w.auth.store.id).order_by(StockMovement.id)).all()
    assert [item.movement_type for item in movements] == ["RECEIPT", "DAMAGE"]
    assert movements[1].quantity_change == Decimal("-5.000") and movements[1].batch_id == batch_id
    assert movements[1].created_by_user_id == w.auth.admin.id and movements[1].reference_id
    adjustment = w.session.get(StockAdjustment, response.json()["id"])
    assert adjustment.reason == payload["reason"] and adjustment.reference_note == "COUNT-2026-001"


def test_positive_adjustment_creates_traceable_adjustment_batch_without_inventing_receipt(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receive(auth_client, w, admin_headers)
    payload = adjustment_payload(w, movement_type="ADJUSTMENT_IN", quantity_change="2.125", batch_number="COUNT-FOUND-1", expiry_date="2099-12-01")
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert response.status_code == 201, response.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "52.125"
    assert owned_count(w, StockReceipt) == 1 and owned_count(w, InventoryBatch) == 2
    batches = w.session.scalars(select(InventoryBatch).where(InventoryBatch.store_id == w.auth.store.id).order_by(InventoryBatch.id)).all()
    assert batches[0].received_quantity == Decimal("50.000")
    assert batches[1].received_quantity == batches[1].remaining_quantity == Decimal("2.125")
    assert batches[1].supplier_id is None and batches[1].batch_number == "COUNT-FOUND-1"
    movement = w.session.scalar(select(StockMovement).where(StockMovement.batch_id == batches[1].id))
    assert movement.movement_type == "ADJUSTMENT_IN" and movement.quantity_change == Decimal("2.125")


@pytest.mark.parametrize("movement_type", ["ADJUSTMENT_OUT", "DAMAGE"])
def test_negative_adjustment_deducts_multiple_batches_atomically(auth_client, inventory_world, admin_headers, movement_type):
    w = inventory_world
    first = receipt_payload(w)
    first["items"][0].update(quantity_received="3", batch_number="FIRST", expiry_date="2099-01-01")
    receive(auth_client, w, admin_headers, **first)
    second = receipt_payload(w)
    second["items"][0].update(quantity_received="4", batch_number="SECOND", expiry_date=None)
    receive(auth_client, w, admin_headers, **second)
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w, quantity_change="-5", movement_type=movement_type))
    assert response.status_code == 201, response.text
    batches = w.session.scalars(select(InventoryBatch).where(InventoryBatch.store_id == w.auth.store.id).order_by(InventoryBatch.id)).all()
    assert [batch.remaining_quantity for batch in batches] == [Decimal("0.000"), Decimal("2.000")]
    changed = w.session.scalars(select(StockMovement).where(StockMovement.store_id == w.auth.store.id, StockMovement.movement_type == movement_type)).all()
    assert len(changed) == 2 and sum(item.quantity_change for item in changed) == Decimal("-5.000")
    assert len({item.reference_id for item in changed}) == 1


def test_insufficient_stock_leaves_all_batches_movements_and_key_unchanged(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    payload = adjustment_payload(w, quantity_change="-50.001")
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert response.status_code == 409, response.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "50.000"
    assert owned_count(w, StockAdjustment) == 0 and owned_count(w, StockMovement) == 1
    payload["quantity_change"] = "-50"
    payload["batch_id"] = receipt["items"][0]["batch_id"]
    assert auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload).status_code == 201
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "0.000"


def test_adjustment_replay_preserves_movement_and_conflicting_payload_is_409(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receive(auth_client, w, admin_headers)
    payload = adjustment_payload(w)
    first = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert first.status_code == 201, first.text
    second = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert second.status_code == 201 and second.json() == first.json()
    payload["reason"] = "Changed business intent"
    conflict = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert conflict.status_code == 409, conflict.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "45.000"
    assert owned_count(w, StockAdjustment) == 1 and owned_count(w, StockMovement) == 2


@pytest.mark.parametrize("changes", [
    {"quantity_change": "0"}, {"quantity_change": "-0.0001"}, {"quantity_change": True},
    {"quantity_change": -1.5}, {"quantity_change": "NaN"}, {"quantity_change": "-100000000000"},
    {"movement_type": "SALE"}, {"movement_type": "RECEIPT"}, {"movement_type": "DAMAGE", "quantity_change": "1"},
    {"movement_type": "ADJUSTMENT_IN", "quantity_change": "-1"}, {"reason": "  "},
    {"reason": "ab"}, {"reason": "x" * 1001}, {"store_id": 999}, {"created_by_user_id": 999},
    {"idempotency_key": "short"}, {"idempotency_key": "x" * 129},
])
def test_adjustment_input_validation(auth_client, inventory_world, admin_headers, changes):
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(inventory_world, **changes))
    assert response.status_code == 422, response.text
    assert owned_count(inventory_world, StockMovement) == 0


def test_expiry_disposal_only_deducts_expired_stock_and_preserves_today(auth_client, inventory_world, admin_headers, monkeypatch):
    w = inventory_world
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 11, 2, 6))
    for batch_number, expiry, quantity in [("EXPIRED", "2026-11-01", "3"), ("TODAY", "2026-11-02", "4")]:
        payload = receipt_payload(w)
        payload["items"][0].update(batch_number=batch_number, expiry_date=expiry, quantity_received=quantity)
        receive(auth_client, w, admin_headers, **payload)
    payload = adjustment_payload(w, movement_type="EXPIRY_DISPOSAL", quantity_change="-4")
    rejected = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert rejected.status_code == 409, rejected.text
    payload["quantity_change"] = "-3"
    accepted = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert accepted.status_code == 201, accepted.text
    row = stock(auth_client, w, admin_headers)
    assert row["on_hand_stock"] == row["sellable_stock"] == "4.000" and row["expired_stock"] == "0.000"
    assert owned_count(w, InventoryBatch) == 2 and owned_count(w, StockMovement) == 3


def test_fefo_allocation_is_reusable_nonmutating_scoped_and_ignores_expired_by_default(auth_client, inventory_world, admin_headers, monkeypatch):
    w = inventory_world
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 11, 2, 6))
    created = {}
    for batch_number, expiry in [("NONE", None), ("LATE", "2026-11-20"), ("EARLY", "2026-11-03"), ("OLD", "2026-11-01")]:
        payload = receipt_payload(w)
        payload["items"][0].update(batch_number=batch_number, expiry_date=expiry, quantity_received="2")
        created[batch_number] = receive(auth_client, w, admin_headers, **payload)["items"][0]["batch_id"]
    context = AuthContext(user=w.auth.admin, store=w.auth.store, membership=w.auth.admin_membership)
    plan = inventory.plan_batch_allocation(w.session, context, w.milk.id, Decimal("5.000"))
    assert [(batch.id, amount) for batch, amount in plan] == [(created["EARLY"], Decimal("2.000")), (created["LATE"], Decimal("2.000")), (created["NONE"], Decimal("1.000"))]
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "8.000"
    with pytest.raises(ValueError):
        inventory.plan_batch_allocation(w.session, context, w.foreign_product.id, Decimal(1))


@pytest.mark.parametrize("quantity", [Decimal(0), Decimal(-1), Decimal("0.0001"), Decimal(100000000000), Decimal("NaN"), Decimal("Infinity"), 1.25, True])
def test_reusable_fefo_rejects_invalid_quantity_before_any_inventory_change(inventory_world, quantity):
    w = inventory_world
    context = AuthContext(user=w.auth.admin, store=w.auth.store, membership=w.auth.admin_membership)
    with pytest.raises(inventory.InventoryInvalid):
        inventory.plan_batch_allocation(w.session, context, w.milk.id, quantity)
    assert owned_count(w, InventoryBatch) == owned_count(w, StockMovement) == 0


def test_compensating_adjustment_references_original_without_editing_history(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    original_id = receipt["items"][0]["movement_id"]
    original = w.session.get(StockMovement, original_id)
    original_values = (original.quantity_change, original.reference_type, original.reference_id, original.created_at)
    payload = adjustment_payload(w, movement_type="ADJUSTMENT_OUT", quantity_change="-50", batch_id=original.batch_id, correction_of_movement_id=original_id, reason="Reverse erroneous receipt in full")
    accepted = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert accepted.status_code == 201, accepted.text
    w.session.refresh(original)
    assert (original.quantity_change, original.reference_type, original.reference_id, original.created_at) == original_values
    adjustment = w.session.get(StockAdjustment, accepted.json()["id"])
    assert adjustment.correction_of_movement_id == original_id
    payload["idempotency_key"] = f"second-correction-{uuid4().hex}"
    assert auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload).status_code == 409
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "0.000"


def test_positive_compensation_preserves_original_expiry_and_never_makes_expired_stock_sellable(auth_client, inventory_world, admin_headers, monkeypatch):
    w = inventory_world
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 11, 2, 6))
    payload = receipt_payload(w)
    payload["items"][0].update(quantity_received="10", expiry_date="2026-11-01")
    received = receive(auth_client, w, admin_headers, **payload)
    removed = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w, quantity_change="-2", batch_id=received["items"][0]["batch_id"]))
    assert removed.status_code == 201, removed.text
    original_movement = removed.json()["movements"][0]
    compensating = adjustment_payload(w, movement_type="ADJUSTMENT_IN", quantity_change="2", correction_of_movement_id=original_movement["id"], reason="Restore incorrectly deducted expired stock")
    invalid = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=compensating | {"expiry_date": "2099-12-01"})
    assert invalid.status_code == 422, invalid.text
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=compensating)
    assert response.status_code == 201, response.text
    row = stock(auth_client, w, admin_headers)
    assert row["on_hand_stock"] == row["expired_stock"] == "10.000" and row["sellable_stock"] == "0.000"
    new_batch = w.session.get(InventoryBatch, response.json()["batch_id"])
    assert new_batch.expiry_date == date(2026, 11, 1)


def test_positive_adjustment_cannot_silently_inflate_original_received_quantity(auth_client, inventory_world, admin_headers):
    w = inventory_world
    received = receive(auth_client, w, admin_headers)
    batch_id = received["items"][0]["batch_id"]
    payload = adjustment_payload(w, movement_type="ADJUSTMENT_IN", quantity_change="1", batch_id=batch_id)
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert response.status_code == 422, response.text
    batch = w.session.get(InventoryBatch, batch_id)
    assert batch.received_quantity == batch.remaining_quantity == Decimal("50.000")


def test_reconciliation_detects_discrepancy_without_overwriting_quantities(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    response = auth_client.get("/api/inventory/reconciliation", headers=admin_headers)
    assert_page(response, 0)
    batch = w.session.get(InventoryBatch, receipt["items"][0]["batch_id"])
    batch.remaining_quantity = Decimal("49.000")
    w.session.flush()  # deliberate isolated-fixture discrepancy, never development data
    rows = assert_page(auth_client.get("/api/inventory/reconciliation", headers=admin_headers), 1)
    assert rows[0]["batch_id"] == batch.id
    w.session.refresh(batch)
    assert batch.remaining_quantity == Decimal("49.000")
    assert w.session.get(StockMovement, receipt["items"][0]["movement_id"]).quantity_change == Decimal("50.000")


def test_receipt_failure_during_mysql_flush_rolls_back_all_documents_and_recovers(auth_client, inventory_world, admin_headers):
    w = inventory_world
    # Release fixture records into the still-open outer transaction. A request's
    # failed savepoint rollback must not remove the authentication fixtures.
    assert auth_client.post("/api/categories", headers=admin_headers, json={"name": "Before inventory failure"}).status_code == 201
    triggered = []

    def violate_check(session, flush_context, instances):
        for item in session.new:
            if isinstance(item, StockReceiptItem) and item.product_id == w.bread.id:
                item.purchase_cost = Decimal("-1.00")
                triggered.append(True)
                break

    event.listen(w.session, "before_flush", violate_check)
    try:
        payload = receipt_payload(w)
        payload["items"].append({"product_id": w.bread.id, "quantity_received": "5.000", "purchase_cost": "100.00", "batch_number": "FAIL-SECOND-LINE"})
        # The first line and both batches have already flushed when the second
        # line fails its real MySQL CHECK, exercising partial-write rollback.
        failed = auth_client.post("/api/inventory/receipts", headers=admin_headers, json=payload)
    finally:
        event.remove(w.session, "before_flush", violate_check)
    assert triggered and failed.status_code == 503, failed.text
    assert "insert into" not in failed.text.lower() and "traceback" not in failed.text.lower()
    assert w.session.is_active
    for model in (StockReceipt, StockReceiptItem, InventoryBatch, StockMovement):
        assert owned_count(w, model) == 0
    receive(auth_client, w, admin_headers)


def test_adjustment_failure_during_movement_flush_restores_batch_balance(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    triggered = []

    def violate_check(session, flush_context, instances):
        for item in session.new:
            if isinstance(item, StockMovement) and item.movement_type == "DAMAGE":
                item.quantity_change = Decimal("0.000")
                triggered.append(True)

    event.listen(w.session, "before_flush", violate_check)
    try:
        failed = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w))
    finally:
        event.remove(w.session, "before_flush", violate_check)
    assert triggered and failed.status_code == 503, failed.text
    assert "traceback" not in failed.text.lower() and "insert into" not in failed.text.lower()
    batch = w.session.get(InventoryBatch, receipt["items"][0]["batch_id"])
    w.session.refresh(batch)
    assert batch.remaining_quantity == Decimal("50.000")
    assert owned_count(w, StockMovement) == 1 and owned_count(w, StockAdjustment) == 0
    recovered = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w))
    assert recovered.status_code == 201, recovered.text


def test_movements_filter_by_product_type_batch_user_date_and_are_not_editable(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    response = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w))
    assert response.status_code == 201, response.text
    batch_id = receipt["items"][0]["batch_id"]
    for filters, count in [({"product_id": w.milk.id}, 2), ({"product_id": w.bread.id}, 0), ({"movement_type": "DAMAGE"}, 1), ({"batch_id": batch_id}, 2), ({"created_by_user_id": w.auth.admin.id}, 2), ({"created_by_user_id": w.auth.cashier.id}, 0), ({"date_from": "2099-01-01"}, 0), ({"date_to": "2000-01-01"}, 0)]:
        assert_page(auth_client.get("/api/inventory/movements", headers=admin_headers, params=filters), count)
    movement_id = receipt["items"][0]["movement_id"]
    for method in ("patch", "delete"):
        response = getattr(auth_client, method)(f"/api/inventory/movements/{movement_id}", headers=admin_headers)
        assert response.status_code in {404, 405}
    assert owned_count(w, StockMovement) == 2


def test_movement_date_filters_use_store_local_midnight_instead_of_utc_date(auth_client, inventory_world, admin_headers):
    w = inventory_world
    received = receive(auth_client, w, admin_headers)
    movement = w.session.get(StockMovement, received["items"][0]["movement_id"])
    movement.created_at = datetime(2026, 11, 1, 19, 30)  # Karachi 2026-11-02 00:30
    w.session.flush()
    params = {"date_from": "2026-11-02", "date_to": "2026-11-02"}
    assert_page(auth_client.get("/api/inventory/movements", headers=admin_headers, params=params), 1)
    params = {"date_from": "2026-11-01", "date_to": "2026-11-01"}
    assert_page(auth_client.get("/api/inventory/movements", headers=admin_headers, params=params), 0)
    params = {"date_from": "2026-11-03", "date_to": "2026-11-01"}
    assert auth_client.get("/api/inventory/movements", headers=admin_headers, params=params).status_code == 422


@pytest.mark.parametrize("endpoint,params", [
    ("movements", {"date_from": "0001-01-01"}),
    ("receipts", {"date_from": "0001-01-01", "date_to": "0001-01-01"}),
    ("receipts", {"date_to": "9999-12-31"}),
])
def test_calendar_extremes_return_safe_validation_errors_and_next_read_recovers(auth_client, inventory_world, admin_headers, endpoint, params):
    # Karachi's positive UTC offset underflows year 1 at local midnight; the
    # exclusive upper bound cannot add another day after 9999-12-31.
    response = auth_client.get(f"/api/inventory/{endpoint}", headers=admin_headers, params=params)
    assert response.status_code == 422, response.text
    assert "calendar range" in response.json()["detail"]
    assert "traceback" not in response.text.lower() and "select " not in response.text.lower()
    assert_page(auth_client.get(f"/api/inventory/{endpoint}", headers=admin_headers), 0)


def test_idempotency_key_case_is_significant(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receive(auth_client, w, admin_headers, idempotency_key="Receipt-Case-Sensitive")
    receive(auth_client, w, admin_headers, idempotency_key="receipt-case-sensitive")
    assert owned_count(w, StockReceipt) == 2 and stock(auth_client, w, admin_headers)["on_hand_stock"] == "100.000"


def test_inventory_lists_paginate_stably_and_search_literal_text(auth_client, inventory_world, admin_headers):
    w = inventory_world
    for invoice in ("Special %_ invoice", "Normal invoice", "Other invoice"):
        receive(auth_client, w, admin_headers, supplier_invoice_number=invoice)
    first = assert_page(auth_client.get("/api/inventory/receipts", headers=admin_headers, params={"page_size": 1}), 3, page_size=1)
    second = assert_page(auth_client.get("/api/inventory/receipts", headers=admin_headers, params={"page_size": 1, "page": 2}), 3, page=2, page_size=1)
    assert first[0]["id"] != second[0]["id"]
    for search in ("%", "_", "%_"):
        rows = assert_page(auth_client.get("/api/inventory/receipts", headers=admin_headers, params={"search": search}), 1)
        assert rows[0]["supplier_invoice_number"] == "Special %_ invoice"
    assert_page(auth_client.get("/api/inventory/movements", headers=admin_headers, params={"page_size": 1}), 3, page_size=1)


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 101}, {"sort_by": "DROP TABLE users"}, {"sort_order": "random"}, {"search": "x" * 201}])
@pytest.mark.parametrize("endpoint", ["stock", "receipts", "movements"])
def test_inventory_query_bounds_and_sort_allowlist(auth_client, inventory_world, admin_headers, endpoint, params):
    response = auth_client.get(f"/api/inventory/{endpoint}", headers=admin_headers, params=params)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 101}, {"search": "x" * 201}, {"kind": "unknown"}])
def test_alert_query_bounds_and_kind_allowlist(auth_client, inventory_world, admin_headers, params):
    response = auth_client.get("/api/inventory/alerts", headers=admin_headers, params=params)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("path", ["stock", "receipts", "receipts/1", "products/1/stock", "products/1/batches", "movements", "alerts", "summary", "reconciliation"])
def test_inventory_requires_authentication(auth_client, path):
    assert auth_client.get(f"/api/inventory/{path}").status_code == 401


def test_cashier_reads_permitted_stock_but_cannot_receive_adjust_or_reconcile(auth_client, inventory_world, cashier_headers, admin_headers):
    w = inventory_world
    receive(auth_client, w, admin_headers)
    assert auth_client.get("/api/inventory/stock", headers=cashier_headers).status_code == 200
    assert stock(auth_client, w, cashier_headers)["on_hand_stock"] == "50.000"
    for endpoint in ("receipts", "adjustments"):
        payload = receipt_payload(w) if endpoint == "receipts" else adjustment_payload(w)
        denied = auth_client.post(f"/api/inventory/{endpoint}", headers=cashier_headers, json=payload)
        assert denied.status_code == 403, denied.text
    assert auth_client.get("/api/inventory/reconciliation", headers=cashier_headers).status_code == 403


def test_inventory_mutations_recheck_current_role_and_membership(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receive(auth_client, w, admin_headers)
    w.auth.admin_membership.role = Role.CASHIER
    w.session.flush()
    assert auth_client.post("/api/inventory/receipts", headers=admin_headers, json=receipt_payload(w)).status_code == 403
    assert auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=adjustment_payload(w)).status_code == 403
    w.auth.admin_membership.is_active = False
    w.session.flush()
    assert auth_client.get("/api/inventory/stock", headers=admin_headers).status_code == 401


def test_foreign_store_cannot_read_receipt_stock_batches_or_adjust_selected_batch(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    token = issue_access_token(w.auth.outsider.id, w.auth.other_store.id)
    other = {"Authorization": f"Bearer {token.token}"}
    for path in (f"receipts/{receipt['id']}", f"products/{w.milk.id}/stock", f"products/{w.milk.id}/batches"):
        denied = auth_client.get(f"/api/inventory/{path}", headers=other)
        assert denied.status_code == 404, denied.text
    for endpoint in ("receipts", "movements", "reconciliation"):
        assert_page(auth_client.get(f"/api/inventory/{endpoint}", headers=other), 0)
    alerts = assert_page(auth_client.get("/api/inventory/alerts", headers=other), 1)
    assert alerts[0]["product_id"] == w.foreign_product.id
    payload = adjustment_payload(w, product_id=w.foreign_product.id, batch_id=receipt["items"][0]["batch_id"])
    denied = auth_client.post("/api/inventory/adjustments", headers=other, json=payload)
    assert denied.status_code == 404, denied.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "50.000"


def test_foreign_original_correction_and_product_batch_mismatch_rejected(auth_client, inventory_world, admin_headers):
    w = inventory_world
    receipt = receive(auth_client, w, admin_headers)
    payload = adjustment_payload(w, product_id=w.bread.id, batch_id=receipt["items"][0]["batch_id"])
    denied = auth_client.post("/api/inventory/adjustments", headers=admin_headers, json=payload)
    assert denied.status_code == 404, denied.text
    token = issue_access_token(w.auth.outsider.id, w.auth.other_store.id)
    other = {"Authorization": f"Bearer {token.token}"}
    payload = adjustment_payload(w, product_id=w.foreign_product.id, correction_of_movement_id=receipt["items"][0]["movement_id"])
    assert auth_client.post("/api/inventory/adjustments", headers=other, json=payload).status_code == 404


def test_receipt_and_adjustment_keys_are_scoped_to_store(auth_client, inventory_world, admin_headers):
    w = inventory_world
    key = f"shared-{uuid4().hex}"
    receive(auth_client, w, admin_headers, idempotency_key=key)
    token = issue_access_token(w.auth.outsider.id, w.auth.other_store.id)
    other = {"Authorization": f"Bearer {token.token}"}
    payload = receipt_payload(w, idempotency_key=key, supplier_id=w.foreign_supplier.id)
    payload["items"][0]["product_id"] = w.foreign_product.id
    accepted = auth_client.post("/api/inventory/receipts", headers=other, json=payload)
    assert accepted.status_code == 201, accepted.text
    for headers, product_id in ((admin_headers, w.milk.id), (other, w.foreign_product.id)):
        adjustment = adjustment_payload(w, product_id=product_id, idempotency_key=key)
        accepted = auth_client.post("/api/inventory/adjustments", headers=headers, json=adjustment)
        assert accepted.status_code == 201, accepted.text
    assert stock(auth_client, w, admin_headers)["on_hand_stock"] == "45.000"


def test_expiry_alert_windows_and_summary_are_real_store_scoped_aggregates(auth_client, inventory_world, admin_headers, monkeypatch):
    w = inventory_world
    today = date(2026, 11, 2)
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(2026, 11, 2, 6))
    expected = {}
    for label, days, status in [("EXPIRED", -1, "EXPIRED"), ("TODAY", 0, "EXPIRING_3_DAYS"), ("THREE", 3, "EXPIRING_3_DAYS"), ("FOUR", 4, "EXPIRING_7_DAYS"), ("SEVEN", 7, "EXPIRING_7_DAYS"), ("EIGHT", 8, "EXPIRING_30_DAYS"), ("THIRTY", 30, "EXPIRING_30_DAYS"), ("FRESH", 31, "FRESH"), ("NONE", None, "NO_EXPIRY")]:
        payload = receipt_payload(w)
        payload["items"][0].update(quantity_received="1", batch_number=label, expiry_date=(today + timedelta(days=days)).isoformat() if days is not None else None)
        receive(auth_client, w, admin_headers, **payload)
        expected[label] = status
    batches = assert_page(auth_client.get(f"/api/inventory/products/{w.milk.id}/batches", headers=admin_headers), 9)
    assert {row["batch_number"]: row["expiry_status"] for row in batches} == expected
    summary = auth_client.get("/api/inventory/summary", headers=admin_headers)
    assert summary.status_code == 200, summary.text
    result = summary.json()
    assert result["on_hand_units"] == "9.000" and result["expired_units"] == "1.000" and result["sellable_units"] == "8.000"
    assert result["out_of_stock_products"] == 1  # bread; disabled product excluded
    assert result["low_stock_products"] == 2  # inclusive <= threshold; includes zero
    assert result["expired_batches"] == 1 and result["expiring_batches"] == 6
    assert result["store_date"] == "2026-11-02" and result["timezone"] == "Asia/Karachi"
    # An expired batch remains physical until explicit authorized disposal.
    assert owned_count(w, InventoryBatch) == 9 and owned_count(w, StockMovement) == 9


@pytest.fixture
def concurrent_inventory_world(auth_settings):
    """Independent committed transactions, restricted to this UUID-owned store."""
    engine = get_database_engine()
    suffix = uuid4().hex
    code = f"INV-CONCURRENT-{suffix}"
    with Session(engine, expire_on_commit=False) as session:
        store = Store(code=code, name="Isolated inventory concurrency verification")
        user = User(full_name="Inventory concurrency verifier", email=f"inventory-concurrent-{suffix}@example.test", password_hash="not-a-login-credential")
        session.add_all([store, user])
        session.flush()
        membership = StoreMembership(store_id=store.id, user_id=user.id, role=Role.ADMIN)
        category = Category(store_id=store.id, name="Concurrency category")
        supplier = Supplier(store_id=store.id, name="Concurrency supplier")
        session.add_all([membership, category, supplier])
        session.flush()
        milk = Product(store_id=store.id, category_id=category.id, name="Concurrency milk", sku="CONCURRENT-MILK", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"))
        session.add(milk)
        session.commit()
        store_id, user_id = store.id, user.id
        token = issue_access_token(user_id, store_id)
        w = SimpleNamespace(store_id=store_id, user_id=user_id, milk=milk, supplier=supplier, headers={"Authorization": f"Bearer {token.token}"})
    app = create_app()

    def isolated_session():
        with Session(engine, expire_on_commit=False) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise

    app.dependency_overrides[get_database_session] = isolated_session
    w.app = app
    try:
        yield w
    finally:
        app.dependency_overrides.clear()
        # Guard exact IDs AND UUID identities before deleting only our fixture.
        # RESTRICT foreign keys prevent accidental deletion of retained history.
        with engine.begin() as connection:
            assert connection.scalar(select(Store.code).where(Store.id == store_id)) == code
            assert connection.scalar(select(User.email).where(User.id == user_id)) == f"inventory-concurrent-{suffix}@example.test"
            memberships = connection.execute(select(StoreMembership.store_id).where(StoreMembership.user_id == user_id)).scalars().all()
            assert memberships == [store_id]
            for table in reversed(Base.metadata.sorted_tables):
                if table.name not in {"stores", "users"} and "store_id" in table.c:
                    connection.execute(delete(table).where(table.c.store_id == store_id))
            connection.execute(delete(Store).where(Store.id == store_id, Store.code == code))
            connection.execute(delete(User).where(User.id == user_id, User.email == f"inventory-concurrent-{suffix}@example.test"))


def concurrent_requests(w, endpoint, payloads):
    barrier = Barrier(len(payloads))

    def submit(payload):
        # Each request obtains a separate MySQL Session/connection, with the
        # barrier aligning competing transactions rather than serial HTTP calls.
        with TestClient(w.app) as client:
            barrier.wait(timeout=10)
            response = client.post(f"/api/inventory/{endpoint}", headers=w.headers, json=payload)
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(payloads)) as executor:
        return list(executor.map(submit, payloads))


def concurrency_counts(w):
    with Session(get_database_engine()) as session:
        counts = {model.__tablename__: session.scalar(select(func.count()).select_from(model).where(model.store_id == w.store_id)) for model in (StockReceipt, StockAdjustment, StockMovement, InventoryBatch)}
        counts["remaining"] = session.scalar(select(func.coalesce(func.sum(InventoryBatch.remaining_quantity), 0)).where(InventoryBatch.store_id == w.store_id))
        counts["movement_balance"] = session.scalar(select(func.coalesce(func.sum(StockMovement.quantity_change), 0)).where(StockMovement.store_id == w.store_id))
        assert counts["remaining"] == counts["movement_balance"]
        return counts


def test_concurrent_identical_receipts_create_exactly_one_document_batch_and_movement(concurrent_inventory_world):
    w = concurrent_inventory_world
    payload = receipt_payload(w)
    results = concurrent_requests(w, "receipts", [payload, payload])
    assert [status for status, _ in results] == [201, 201], results
    assert results[0][1] == results[1][1]
    counts = concurrency_counts(w)
    assert counts["stock_receipts"] == counts["stock_movements"] == counts["inventory_batches"] == 1
    assert counts["remaining"] == Decimal("50.000")


def test_concurrent_same_receipt_key_different_intent_has_one_winner_and_one_conflict(concurrent_inventory_world):
    w = concurrent_inventory_world
    first = receipt_payload(w)
    other = receipt_payload(w, idempotency_key=first["idempotency_key"])
    other["items"][0]["quantity_received"] = "60"
    results = concurrent_requests(w, "receipts", [first, other])
    assert sorted(status for status, _ in results) == [201, 409], results
    counts = concurrency_counts(w)
    assert counts["stock_receipts"] == counts["stock_movements"] == 1
    assert counts["remaining"] in {Decimal("50.000"), Decimal("60.000")}


def test_concurrent_distinct_receipts_do_not_lose_updates(concurrent_inventory_world):
    w = concurrent_inventory_world
    results = concurrent_requests(w, "receipts", [receipt_payload(w), receipt_payload(w)])
    assert [status for status, _ in results] == [201, 201], results
    counts = concurrency_counts(w)
    assert counts["stock_receipts"] == counts["stock_movements"] == counts["inventory_batches"] == 2
    assert counts["remaining"] == Decimal("100.000")


def test_concurrent_duplicate_adjustment_records_exactly_one_deduction(concurrent_inventory_world):
    w = concurrent_inventory_world
    with TestClient(w.app) as client:
        receive(client, w, w.headers)
    payload = adjustment_payload(w)
    results = concurrent_requests(w, "adjustments", [payload, payload])
    assert [status for status, _ in results] == [201, 201], results
    assert results[0][1] == results[1][1]
    counts = concurrency_counts(w)
    assert counts["stock_adjustments"] == 1 and counts["stock_movements"] == 2
    assert counts["remaining"] == Decimal("45.000")


def test_concurrent_same_adjustment_key_different_intent_conflicts(concurrent_inventory_world):
    w = concurrent_inventory_world
    with TestClient(w.app) as client:
        receive(client, w, w.headers)
    first = adjustment_payload(w)
    other = first | {"quantity_change": "-6"}
    results = concurrent_requests(w, "adjustments", [first, other])
    assert sorted(status for status, _ in results) == [201, 409], results
    counts = concurrency_counts(w)
    assert counts["stock_adjustments"] == 1 and counts["stock_movements"] == 2
    assert counts["remaining"] in {Decimal("44.000"), Decimal("45.000")}


def test_concurrent_deductions_cannot_overdraw_or_partially_commit(concurrent_inventory_world):
    w = concurrent_inventory_world
    with TestClient(w.app) as client:
        receive(client, w, w.headers)
    results = concurrent_requests(w, "adjustments", [adjustment_payload(w, quantity_change="-40"), adjustment_payload(w, quantity_change="-40")])
    assert sorted(status for status, _ in results) == [201, 409], results
    counts = concurrency_counts(w)
    assert counts["stock_adjustments"] == 1 and counts["stock_movements"] == 2
    assert counts["remaining"] == Decimal("10.000")
    with Session(get_database_engine()) as session:
        assert all(value >= 0 for value in session.scalars(select(InventoryBatch.remaining_quantity).where(InventoryBatch.store_id == w.store_id)))
