"""Real MySQL POS HTTP contracts, exact money and immutable audit lineage.

These fixtures run inside the existing rollback-only auth transaction. True
independent-transaction races live in test_pos_concurrency.py.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pos_helpers import (
    count,
    post_return,
    post_sale,
    receive,
    reconciliation,
    return_payload,
    sale_payload,
    stock,
)
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from app.core.database import get_database_session
from app.main import create_app
from app.models import (
    HistoricalSale,
    InventoryBatch,
    MLForecastPoint,
    MLForecastRun,
    MLModelActivationEvent,
    MLModelRelease,
    MLModelVersion,
    MLReorderAssessment,
    PosReturn,
    PosReturnAllocation,
    PosReturnItem,
    PosSale,
    PosSaleBatchAllocation,
    PosSaleItem,
    Product,
    StockMovement,
)
from app.services import inventory, pos

pytestmark = pytest.mark.integration


def test_cash_sale_has_exact_cash_change_price_and_store_actor_snapshots(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    row = post_sale(auth_client, w, quantity="2.000", cash="25.00")
    assert row["status"] == "COMPLETED" and row["source_kind"] == "POS_LIVE"
    assert row["store_id"] == w.auth.store.id and row["created_by_user_id"] == w.auth.cashier.id
    assert row["created_by_name"] == w.auth.cashier.full_name and row["store_name"] == w.auth.store.name
    assert row["currency"] == "PKR" and row["payment_method"] == "CASH"
    assert row["subtotal"] == row["total"] == "20.02" and row["tax"] == "0.00"
    assert row["cash_tendered"] == "25.00" and row["change"] == "4.98"
    assert row["business_date"] == w.today.isoformat() and row["created_at"].endswith("+00:00")
    line = row["items"][0]
    assert (line["product_id"], line["product_name"], line["sku"], line["barcode"], line["unit"]) == (w.milk.id, w.milk.name, "POS-0001", "0000000000123", "litre")
    assert line["quantity"] == "2.000" and line["unit_price"] == "10.01" and line["line_total"] == "20.02"
    assert stock(auth_client, w)["on_hand_stock"] == "98.000"
    assert count(w, PosSale) == count(w, PosSaleItem) == count(w, PosSaleBatchAllocation) == 1
    assert row["returns"] == [] and row["refunded_total"] == "0.00" and row["net_total"] == "20.02"
    response = auth_client.get(f"/api/pos/sales/{row['id']}", headers=w.cashier_headers)
    assert response.status_code == 200 and response.json() == row and response.headers["cache-control"] == "no-store"
    reconciliation(auth_client, w)


def test_duplicate_scans_aggregate_fractional_quantity_before_money_rounding(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w, items=[{"product_id": w.milk.id, "quantity": "0.125", "reviewed_unit_price": "10.01"}, {"product_id": w.milk.id, "quantity": "0.375", "reviewed_unit_price": "10.01"}], cash="10.00")
    row = post_sale(auth_client, w, payload)
    assert len(row["items"]) == 1
    assert row["items"][0]["quantity"] == "0.500" and row["total"] == "5.01" and row["change"] == "4.99"
    assert stock(auth_client, w)["on_hand_stock"] == "99.500"
    assert count(w, PosSaleBatchAllocation) == 1


def test_multiple_products_preserve_first_seen_positions_and_round_each_aggregated_line(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    receive(auth_client, w, w.bread)
    payload = sale_payload(w, items=[{"product_id": w.bread.id, "quantity": "0.125", "reviewed_unit_price": "3.25"}, {"product_id": w.milk.id, "quantity": "0.500", "reviewed_unit_price": "10.01"}, {"product_id": w.bread.id, "quantity": "0.125", "reviewed_unit_price": "3.25"}])
    row = post_sale(auth_client, w, payload)
    assert [line["product_id"] for line in row["items"]] == [w.bread.id, w.milk.id]
    assert [line["position"] for line in row["items"]] == [1, 2]
    assert [line["line_total"] for line in row["items"]] == ["0.81", "5.01"]
    assert row["total"] == "5.82"


def test_fefo_spans_expiry_batches_before_no_expiry_and_has_strong_movement_lineage(auth_client, pos_world):
    w = pos_world
    stable = receive(auth_client, w, quantity="100", batch_number="NO-EXPIRY")
    later = receive(auth_client, w, quantity="30", expiry=w.today + timedelta(days=2), batch_number="LATER")
    first = receive(auth_client, w, quantity="20", expiry=w.today, batch_number="TODAY")
    row = post_sale(auth_client, w, quantity="60", cash="1000")
    line = row["items"][0]
    allocations = line["allocations"]
    assert [item["batch_id"] for item in allocations] == [first["items"][0]["batch_id"], later["items"][0]["batch_id"], stable["items"][0]["batch_id"]]
    assert [item["quantity"] for item in allocations] == ["20.000", "30.000", "10.000"]
    for allocation in allocations:
        movement = w.session.get(StockMovement, allocation["movement_id"])
        assert movement.movement_type == "SALE" and movement.quantity_change == -Decimal(allocation["quantity"])
        assert movement.batch_id == allocation["batch_id"] and movement.product_id == w.milk.id and movement.store_id == w.auth.store.id
        assert movement.created_by_user_id == w.auth.cashier.id
        assert movement.reference_type == "POS_SALE" and movement.reference_id == str(row["id"])
        assert movement.pos_sale_allocation_id == allocation["id"]
        assert w.session.get(PosSaleBatchAllocation, allocation["id"]).sale_item_id == line["id"]
    assert stock(auth_client, w)["on_hand_stock"] == "90.000"
    movements = auth_client.get("/api/inventory/movements", headers=w.admin_headers, params={"movement_type": "SALE"})
    assert movements.status_code == 200 and movements.json()["total"] == 3
    reconciliation(auth_client, w)


def test_equal_expiry_uses_batch_id_tiebreaker(auth_client, pos_world):
    w = pos_world
    first = receive(auth_client, w, quantity="1", expiry=w.today)
    second = receive(auth_client, w, quantity="1", expiry=w.today)
    row = post_sale(auth_client, w, quantity="1.500")
    allocations = row["items"][0]["allocations"]
    assert [(x["batch_id"], x["quantity"]) for x in allocations] == [(first["items"][0]["batch_id"], "1.000"), (second["items"][0]["batch_id"], "0.500")]


def test_quote_is_fresh_read_only_and_does_not_reserve_or_write_stock(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="3")
    before = count(w, StockMovement)
    response = auth_client.post("/api/pos/sales/quote", headers=w.cashier_headers, json={"items": [{"product_id": w.milk.id, "quantity": "0.125"}]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == body["subtotal"] == "1.25" and body["tax"] == "0.00" and body["currency"] == "PKR"
    assert body["items"][0]["quantity"] == "0.125" and body["items"][0]["unit_price"] == "10.01"
    assert body["store_date"] == w.today.isoformat() and body["quoted_at"]
    assert response.headers["cache-control"] == "no-store"
    assert count(w, PosSale) == 0 and count(w, StockMovement) == before
    assert stock(auth_client, w)["on_hand_stock"] == "3.000"


@pytest.mark.parametrize("query", ["0000000000123", "POS-0001", "pos-0001"])
def test_exact_scans_preserve_barcode_leading_zeros_and_sku_matching(auth_client, pos_world, query):
    w = pos_world
    response = auth_client.get("/api/pos/catalog/search", headers=w.cashier_headers, params={"query": query, "exact": True})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1 and items[0]["id"] == w.milk.id and items[0]["barcode"] == "0000000000123"
    assert items[0]["selling_price"] == "10.01" and items[0]["inventory_initialized"] is False
    assert response.headers["cache-control"] == "no-store"


def test_manual_search_missing_barcode_no_match_and_inactive_exclusion(auth_client, pos_world):
    w = pos_world
    response = auth_client.get("/api/pos/catalog/search", headers=w.cashier_headers, params={"query": "Synthetic bread"})
    assert response.status_code == 200 and response.json()["items"][0]["barcode"] is None
    for query in ("UNKNOWN-SCAN", "POS-INACTIVE"):
        response = auth_client.get("/api/pos/catalog/search", headers=w.cashier_headers, params={"query": query, "exact": True})
        assert response.status_code == 200 and response.json()["total"] == 0
    assert count(w, Product) == 3


def test_ambiguous_barcode_and_other_product_sku_refuses_implicit_selection(auth_client, pos_world):
    w = pos_world
    w.bread.sku = w.milk.barcode
    w.session.commit()
    response = auth_client.get("/api/pos/catalog/search", headers=w.cashier_headers, params={"query": w.milk.barcode, "exact": True})
    assert response.status_code == 409, response.text
    assert "AMBIGUOUS_SCAN" in response.text
    assert count(w, PosSale) == 0


@pytest.mark.parametrize("query", ["x" * 201, "\x00", "bad\nscan", "\x7f", "\nPOS-0001", "POS-0001\t", "POS-\u200b0001", "bad\x1fscan"])
def test_scan_validation_rejects_unsafe_or_unbounded_text(auth_client, pos_world, query):
    response = auth_client.get("/api/pos/catalog/search", headers=pos_world.cashier_headers, params={"query": query, "exact": True})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("query", ["", "  ", "\t"])
def test_empty_exact_scans_are_ignored_without_catalog_or_sale_changes(auth_client, pos_world, query):
    w = pos_world
    response = auth_client.get("/api/pos/catalog/search", headers=w.cashier_headers, params={"query": query, "exact": True})
    assert response.status_code == 200 and response.json()["items"] == []
    assert count(w, PosSale) == 0 and count(w, Product) == 3


@pytest.mark.parametrize("quantity", ["0", "-1", "0.0001", "100000000000", "NaN", "Infinity", "1e2", "+1", "-0", "", True, False, 0.25, None])
def test_invalid_quantities_cannot_write_sale_or_mutate_batches(auth_client, pos_world, quantity):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    payload["items"][0]["quantity"] = quantity
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosSale) == 0 and stock(auth_client, w)["on_hand_stock"] == "100.000"
    assert count(w, StockMovement) == 1


@pytest.mark.parametrize("field,value", [("cash_tendered", "-1"), ("cash_tendered", "NaN"), ("cash_tendered", "1.001"), ("cash_tendered", 10.01), ("cash_tendered", True), ("cash_tendered", "10000000000"), ("reviewed_total", "-1"), ("reviewed_total", "1.001"), ("reviewed_total", 10.01), ("reviewed_total", "Infinity")])
def test_money_transport_rejects_float_nonfinite_scale_and_overflow(auth_client, pos_world, field, value):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w) | {field: value}
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosSale) == 0 and count(w, StockMovement) == 1


@pytest.mark.parametrize("price", ["-1", "0.001", 10.01, True, "NaN", "10000000000"])
def test_reviewed_unit_prices_are_exact_and_bounded(auth_client, pos_world, price):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    payload["items"][0]["reviewed_unit_price"] = price
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosSale) == 0


@pytest.mark.parametrize("extra", [{"store_id": 1}, {"created_by_user_id": 1}, {"role": "ADMIN"}, {"total": "0.01"}, {"discount": "0.01"}, {"tax": "0.01"}, {"payment_method": "CARD"}, {"batch_allocations": []}])
def test_checkout_rejects_owner_actor_price_payment_and_allocation_assignment(auth_client, pos_world, extra):
    response = auth_client.post("/api/pos/sales", headers=pos_world.cashier_headers, json=sale_payload(pos_world) | extra)
    assert response.status_code == 422, response.text


def test_duplicate_reviewed_prices_conflict_instead_of_choosing_one(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w, items=[{"product_id": w.milk.id, "quantity": "1", "reviewed_unit_price": "10.01"}, {"product_id": w.milk.id, "quantity": "1", "reviewed_unit_price": "10.02"}])
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosSale) == 0


def test_uninitialized_stock_and_insufficient_tender_cannot_initialize_or_post(auth_client, pos_world):
    w = pos_world
    payload = sale_payload(w)
    missing = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert missing.status_code == 422 and "STOCK_NOT_INITIALIZED" in missing.text
    assert count(w, InventoryBatch) == count(w, StockMovement) == count(w, PosSale) == 0
    receive(auth_client, w)
    insufficient = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload | {"cash_tendered": "10.00"})
    assert insufficient.status_code == 422, insufficient.text
    assert stock(auth_client, w)["on_hand_stock"] == "100.000" and count(w, PosSale) == 0


def test_price_changed_after_quote_requires_new_explicit_approval(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    w.milk.selling_price = Decimal("11.00")
    w.session.commit()
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 409 and "PRICE_CHANGED" in response.text
    assert count(w, PosSale) == 0 and stock(auth_client, w)["on_hand_stock"] == "100.000"
    payload["items"][0]["reviewed_unit_price"] = "11.00"
    payload["reviewed_total"] = "11.00"
    row = post_sale(auth_client, w, payload)
    assert row["total"] == "11.00"


def test_changed_total_rejects_even_when_unit_price_matches(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w, total="10.00"))
    assert response.status_code == 409, response.text
    assert count(w, PosSale) == 0


def test_expired_only_stock_refuses_but_expiry_on_current_local_day_is_sellable(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="20", expiry=w.today - timedelta(days=1))
    rejected = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
    assert rejected.status_code == 409 and "INSUFFICIENT_STOCK" in rejected.text
    receive(auth_client, w, quantity="1", expiry=w.today)
    row = post_sale(auth_client, w)
    assert row["items"][0]["allocations"][0]["expiry_date"] == w.today.isoformat()
    current = stock(auth_client, w)
    assert current["on_hand_stock"] == current["expired_stock"] == "20.000" and current["sellable_stock"] == "0.000"
    reconciliation(auth_client, w)


def test_business_date_and_expiry_use_store_local_midnight_not_utc_day(auth_client, pos_world, monkeypatch):
    w = pos_world
    # 20:00 UTC is already the next business date in Asia/Karachi.
    instant = datetime(2026, 11, 7, 20, 0)
    monkeypatch.setattr(inventory, "utc_now", lambda: instant)
    monkeypatch.setattr(pos, "utc_now", lambda: instant)
    local = inventory.local_date(w.auth.store)
    assert local.isoformat() == "2026-11-08"
    receive(auth_client, w, quantity="1", expiry=local)
    row = post_sale(auth_client, w)
    assert row["business_date"] == "2026-11-08"


def test_failure_on_second_product_rolls_back_first_and_all_audit_rows(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="5")
    receive(auth_client, w, w.bread, quantity="1")
    payload = sale_payload(w, items=[{"product_id": w.milk.id, "quantity": "2", "reviewed_unit_price": "10.01"}, {"product_id": w.bread.id, "quantity": "2", "reviewed_unit_price": "3.25"}])
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 409, response.text
    assert stock(auth_client, w)["on_hand_stock"] == "5.000" and stock(auth_client, w, w.bread)["on_hand_stock"] == "1.000"
    assert count(w, PosSale) == count(w, PosSaleItem) == count(w, PosSaleBatchAllocation) == 0
    assert count(w, StockMovement) == 2
    reconciliation(auth_client, w)


def test_forced_persist_failure_rolls_back_sale_batches_and_first_ledger_write(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="5")

    def fail_allocation(mapper, connection, target):
        if target.store_id == w.auth.store.id:
            raise RuntimeError("Synthetic database write boundary")

    event.listen(PosSaleBatchAllocation, "before_insert", fail_allocation)
    try:
        response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
    finally:
        event.remove(PosSaleBatchAllocation, "before_insert", fail_allocation)
    assert response.status_code == 500 and "Synthetic database" not in response.text
    assert count(w, PosSale) == count(w, PosSaleItem) == count(w, PosSaleBatchAllocation) == 0
    assert stock(auth_client, w)["on_hand_stock"] == "5.000" and count(w, StockMovement) == 1
    post_sale(auth_client, w)
    reconciliation(auth_client, w)


def test_normalized_same_key_replay_and_network_retry_after_commit_never_deduct_twice(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w, quantity="1")
    row = post_sale(auth_client, w, payload)
    payload["items"][0]["quantity"] = "1.000"
    payload["items"][0]["reviewed_unit_price"] = "10.010"  # excessive precision remains invalid input
    assert auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload).status_code == 422
    payload["items"][0]["reviewed_unit_price"] = "10.01"
    replay = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert replay.status_code == 200 and replay.json() == row
    recovery = auth_client.get("/api/pos/sales/recover", headers=w.cashier_headers, params={"idempotency_key": payload["idempotency_key"]})
    assert recovery.status_code == 200 and recovery.json() == row
    assert count(w, PosSale) == 1 and count(w, StockMovement) == 2 and stock(auth_client, w)["on_hand_stock"] == "99.000"


def test_replay_rejects_changed_payload_and_receipt_numbers_are_unique(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    first = post_sale(auth_client, w, payload)
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload | {"cash_tendered": "1001.00"})
    assert response.status_code == 409, response.text
    second = post_sale(auth_client, w)
    assert first["receipt_number"] != second["receipt_number"]
    assert count(w, PosSale) == 2 and stock(auth_client, w)["on_hand_stock"] == "98.000"


def test_same_intent_replays_after_application_recreation(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    row = post_sale(auth_client, w, payload)
    replacement = create_app()
    replacement.dependency_overrides[get_database_session] = lambda: w.session
    with TestClient(replacement) as client:
        replay = client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
        assert replay.status_code == 200 and replay.json() == row
    assert stock(auth_client, w)["on_hand_stock"] == "99.000"


def test_catalog_changes_preserve_completed_sale_name_barcode_price_and_unit(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    sale = post_sale(auth_client, w)
    original = {key: sale["items"][0][key] for key in ("product_name", "sku", "barcode", "unit", "unit_price", "line_total", "quantity", "allocations")}
    w.milk.name, w.milk.sku, w.milk.barcode, w.milk.unit = "Renamed after sale", "NEW-SKU", "0000999", "kg"
    w.milk.selling_price = Decimal("999.00")
    w.session.commit()
    detail = auth_client.get(f"/api/pos/sales/{sale['id']}", headers=w.cashier_headers)
    assert detail.status_code == 200
    assert {key: detail.json()["items"][0][key] for key in original} == original


def test_foreign_and_missing_products_cannot_be_quoted_or_sold(auth_client, pos_world):
    w = pos_world
    for product_id in (w.foreign.id, 2147483647):
        quote = auth_client.post("/api/pos/sales/quote", headers=w.cashier_headers, json={"items": [{"product_id": product_id, "quantity": "1"}]})
        payload = sale_payload(w)
        payload["items"][0]["product_id"] = product_id
        sold = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
        assert quote.status_code == sold.status_code == 404
    assert count(w, PosSale) == 0


def test_inactive_product_cannot_sell_even_with_existing_batch(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    w.milk.is_active = False
    w.session.commit()
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
    assert response.status_code == 422, response.text
    assert "INACTIVE_PRODUCT" in response.text and count(w, PosSale) == 0


def test_cashier_can_only_read_own_receipts_history_recovery_and_returns(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    first = post_sale(auth_client, w)
    second = post_sale(auth_client, w, headers=w.other_cashier_headers)
    own = auth_client.get("/api/pos/sales", headers=w.cashier_headers)
    assert own.status_code == 200 and [row["id"] for row in own.json()["items"]] == [first["id"]]
    admin = auth_client.get("/api/pos/sales", headers=w.admin_headers)
    assert admin.status_code == 200 and admin.json()["total"] == 2
    for path in (f"/api/pos/sales/{second['id']}", f"/api/pos/sales/{second['id']}/returns"):
        assert auth_client.get(path, headers=w.cashier_headers).status_code == 404
    assert auth_client.get("/api/pos/sales/recover", headers=w.cashier_headers, params={"idempotency_key": second["idempotency_key"]}).status_code == 404
    assert auth_client.post(f"/api/pos/sales/{first['id']}/returns", headers=w.cashier_headers, json=return_payload(first)).status_code == 403
    assert auth_client.get("/api/pos/summary", headers=w.cashier_headers).status_code == 403


def test_other_cashier_cannot_replay_or_discover_same_key_receipt(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    post_sale(auth_client, w, payload)
    response = auth_client.post("/api/pos/sales", headers=w.other_cashier_headers, json=payload)
    assert response.status_code == 404, response.text
    assert count(w, PosSale) == 1 and stock(auth_client, w)["on_hand_stock"] == "99.000"


def test_authorization_is_revalidated_before_committed_replay(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    payload = sale_payload(w)
    post_sale(auth_client, w, payload)
    w.auth.cashier_membership.is_active = False
    w.session.commit()
    assert auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload).status_code == 401
    assert auth_client.get("/api/pos/sales/recover", headers=w.cashier_headers, params={"idempotency_key": payload["idempotency_key"]}).status_code == 401


@pytest.mark.parametrize("path", ["/api/pos/catalog/search", "/api/pos/sales", "/api/pos/sales/1", "/api/pos/sales/1/returns", "/api/pos/sales/recover?idempotency_key=unknown-operation", "/api/pos/summary"])
def test_pos_private_reads_require_authentication(auth_client, path):
    assert auth_client.get(path).status_code == 401


@pytest.mark.parametrize("path", ["/api/pos/sales", "/api/pos/sales/quote", "/api/pos/sales/1/returns"])
def test_pos_mutations_require_authentication(auth_client, path):
    assert auth_client.post(path, json={}).status_code == 401


def test_partial_then_full_return_conserves_cash_and_original_batch_lineage(auth_client, pos_world):
    w = pos_world
    first = receive(auth_client, w, quantity="2", expiry=w.today + timedelta(days=3))
    second = receive(auth_client, w, quantity="3")
    sale = post_sale(auth_client, w, quantity="4")
    original_scalar = {key: sale[key] for key in ("id", "receipt_number", "status", "subtotal", "total", "cash_tendered", "change", "created_at")}
    partial = post_return(auth_client, w, sale, quantity="1.250")
    assert partial["refund_amount"] == "12.51" and partial["payment_method"] == "CASH"
    assert partial["items"][0]["allocations"][0]["sale_allocation_id"] == sale["items"][0]["allocations"][0]["id"]
    assert partial["items"][0]["allocations"][0]["batch_id"] == first["items"][0]["batch_id"]
    final = post_return(auth_client, w, sale, quantity="2.750")
    assert final["refund_amount"] == "27.53"
    assert stock(auth_client, w)["on_hand_stock"] == "5.000"
    detail = auth_client.get(f"/api/pos/sales/{sale['id']}", headers=w.cashier_headers).json()
    assert {key: detail[key] for key in original_scalar} == original_scalar
    assert detail["refunded_total"] == "40.04" and detail["net_total"] == "0.00"
    assert detail["items"][0]["returned_quantity"] == "4.000" and detail["items"][0]["returnable_quantity"] == "0.000"
    assert {x["batch_id"] for x in final["items"][0]["allocations"]} == {first["items"][0]["batch_id"], second["items"][0]["batch_id"]}
    for item in (partial, final):
        for allocation in item["items"][0]["allocations"]:
            movement = w.session.get(StockMovement, allocation["movement_id"])
            assert movement.movement_type == "RETURN" and movement.quantity_change == Decimal(allocation["quantity"])
            assert movement.pos_return_allocation_id == allocation["id"] and movement.created_by_user_id == w.auth.admin.id
    reconciliation(auth_client, w)


def test_fractional_partial_refunds_use_cumulative_rounding_and_exact_full_total(auth_client, pos_world):
    w = pos_world
    w.milk.selling_price = Decimal("0.01")
    w.session.commit()
    receive(auth_client, w, quantity="1")
    sale = post_sale(auth_client, w)
    refunds = [post_return(auth_client, w, sale, quantity=quantity)["refund_amount"] for quantity in ("0.333", "0.333", "0.334")]
    assert refunds == ["0.00", "0.01", "0.00"]
    assert sum(map(Decimal, refunds)) == Decimal(sale["total"])
    detail = auth_client.get(f"/api/pos/sales/{sale['id']}", headers=w.admin_headers).json()
    assert detail["net_total"] == "0.00" and stock(auth_client, w)["on_hand_stock"] == "1.000"


def test_damaged_financial_return_never_restocks_and_consumes_original_quantity_cap(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="5")
    sale = post_sale(auth_client, w, quantity="3")
    movements_before = count(w, StockMovement)
    damaged = post_return(auth_client, w, sale, quantity="1", restock=False, condition="DAMAGED")
    assert damaged["refund_amount"] == "10.01"
    assert all(not row["restocked"] and row["movement_id"] is None for row in damaged["items"][0]["allocations"])
    assert count(w, StockMovement) == movements_before and stock(auth_client, w)["on_hand_stock"] == "2.000"
    post_return(auth_client, w, sale, quantity="2")
    assert stock(auth_client, w)["on_hand_stock"] == "4.000"
    blocked = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=return_payload(sale, quantity="0.001"))
    assert blocked.status_code == 409, blocked.text
    assert count(w, PosReturn) == 2
    reconciliation(auth_client, w)


def test_return_replay_is_exact_and_changed_request_cannot_refund_or_restock_twice(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="5")
    sale = post_sale(auth_client, w, quantity="2")
    payload = return_payload(sale)
    returned = post_return(auth_client, w, sale, payload)
    replay = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=payload)
    assert replay.status_code == 200 and replay.json() == returned
    conflict = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=payload | {"reason": "Changed reviewed return reason"})
    assert conflict.status_code == 409
    assert count(w, PosReturn) == count(w, PosReturnItem) == count(w, PosReturnAllocation) == 1
    assert stock(auth_client, w)["on_hand_stock"] == "4.000"


@pytest.mark.parametrize("field,value", [("quantity", "0"), ("quantity", "-1"), ("quantity", "0.0001"), ("quantity", 0.25), ("quantity", "NaN"), ("restock", "true"), ("restock", 1), ("condition", "UNKNOWN")])
def test_return_inputs_are_strict_and_never_write_partial_refunds(auth_client, pos_world, field, value):
    w = pos_world
    receive(auth_client, w)
    sale = post_sale(auth_client, w)
    payload = return_payload(sale)
    payload["items"][0][field] = value
    response = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosReturn) == 0 and stock(auth_client, w)["on_hand_stock"] == "99.000"


@pytest.mark.parametrize("condition", ["DAMAGED", "EXPIRED", "OTHER"])
def test_unsellable_condition_cannot_be_restocked(auth_client, pos_world, condition):
    w = pos_world
    receive(auth_client, w)
    sale = post_sale(auth_client, w)
    payload = return_payload(sale, condition=condition, restock=True)
    response = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=payload)
    assert response.status_code == 422, response.text
    assert count(w, PosReturn) == 0


def test_return_of_now_expired_original_batch_requires_nonrestock_handling(auth_client, pos_world, monkeypatch):
    w = pos_world
    receive(auth_client, w, quantity="3", expiry=w.today)
    sale = post_sale(auth_client, w)
    next_day = datetime.combine(w.today + timedelta(days=1), datetime.min.time()).replace(hour=8)
    monkeypatch.setattr(inventory, "utc_now", lambda: next_day)
    monkeypatch.setattr(pos, "utc_now", lambda: next_day)
    rejected = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=return_payload(sale))
    assert rejected.status_code == 422, rejected.text
    assert count(w, PosReturn) == 0 and stock(auth_client, w)["on_hand_stock"] == "2.000"
    returned = post_return(auth_client, w, sale, restock=False, condition="EXPIRED")
    assert returned["refund_amount"] == "10.01" and stock(auth_client, w)["on_hand_stock"] == "2.000"


def test_return_line_must_belong_to_exact_sale_and_foreign_sale_is_indistinguishable(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    first, second = post_sale(auth_client, w), post_sale(auth_client, w)
    response = auth_client.post(f"/api/pos/sales/{first['id']}/returns", headers=w.admin_headers, json=return_payload(second))
    assert response.status_code == 404
    for path in (f"/api/pos/sales/{first['id']}", f"/api/pos/sales/{first['id']}/returns"):
        assert auth_client.get(path, headers=w.foreign_headers).status_code == 404
    foreign = auth_client.post(f"/api/pos/sales/{first['id']}/returns", headers=w.foreign_headers, json=return_payload(first))
    assert foreign.status_code == 404 and count(w, PosReturn) == 0


def test_multi_line_return_invalid_second_item_rolls_back_first_refund_and_restock(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    receive(auth_client, w, w.bread)
    sale = post_sale(auth_client, w, sale_payload(w, items=[{"product_id": w.milk.id, "quantity": "2", "reviewed_unit_price": "10.01"}, {"product_id": w.bread.id, "quantity": "1", "reviewed_unit_price": "3.25"}]))
    items = [{"sale_item_id": sale["items"][0]["id"], "quantity": "1", "restock": True, "condition": "SELLABLE"}, {"sale_item_id": sale["items"][1]["id"], "quantity": "2", "restock": True, "condition": "SELLABLE"}]
    response = auth_client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=return_payload(sale, items=items))
    assert response.status_code == 409
    assert count(w, PosReturn) == count(w, PosReturnItem) == count(w, PosReturnAllocation) == 0
    assert stock(auth_client, w)["on_hand_stock"] == "98.000" and stock(auth_client, w, w.bread)["on_hand_stock"] == "99.000"
    reconciliation(auth_client, w)


def test_sales_summary_uses_real_pos_events_and_never_synthesizes_missing_days(auth_client, pos_world):
    w = pos_world
    empty = auth_client.get("/api/pos/summary", headers=w.admin_headers)
    assert empty.status_code == 200 and empty.json()["observed_days"] == []
    assert empty.json()["sale_count"] == 0 and empty.json()["gross_sales"] == "0.00"
    receive(auth_client, w)
    sale = post_sale(auth_client, w, quantity="3")
    post_return(auth_client, w, sale, quantity="1", restock=False)
    response = auth_client.get("/api/pos/summary", headers=w.admin_headers, params={"date_from": (w.today - timedelta(days=2)).isoformat(), "date_to": w.today.isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_kind"] == "POS_LIVE" and body["timezone"] == "Asia/Karachi" and body["sale_count"] == 1
    assert body["gross_sales"] == "30.03" and body["refund_amount"] == "10.01" and body["net_sales"] == "20.02"
    assert body["sold_units"] == "3.000" and body["returned_units"] == "1.000" and body["net_units"] == "2.000"
    assert len(body["observed_days"]) == len(body["products"]) == len(body["product_days"]) == 1
    assert body["observed_days"][0]["business_date"] == w.today.isoformat() and body["warnings"]


def test_summary_refund_date_is_event_day_without_rewriting_original_sale_date(auth_client, pos_world, monkeypatch):
    w = pos_world
    receive(auth_client, w)
    sale = post_sale(auth_client, w, quantity="2")
    next_day = datetime.combine(w.today + timedelta(days=1), datetime.min.time()).replace(hour=8)
    monkeypatch.setattr(inventory, "utc_now", lambda: next_day)
    monkeypatch.setattr(pos, "utc_now", lambda: next_day)
    post_return(auth_client, w, sale, quantity="1", restock=False)
    response = auth_client.get("/api/pos/summary", headers=w.admin_headers, params={"date_from": w.today.isoformat(), "date_to": (w.today + timedelta(days=1)).isoformat()})
    assert response.status_code == 200, response.text
    days = {row["business_date"]: row for row in response.json()["observed_days"]}
    assert days[w.today.isoformat()]["gross_sales"] == "20.02" and days[w.today.isoformat()]["refund_amount"] == "0.00"
    assert days[(w.today + timedelta(days=1)).isoformat()]["gross_sales"] == "0.00" and days[(w.today + timedelta(days=1)).isoformat()]["net_sales"] == "-10.01"
    assert auth_client.get(f"/api/pos/sales/{sale['id']}", headers=w.admin_headers).json()["business_date"] == w.today.isoformat()


@pytest.mark.parametrize("path,params", [("sales", {"page": 0}), ("sales", {"page_size": 101}), ("sales", {"sort_by": "DROP TABLE users"}), ("sales", {"sort_order": "random"}), ("sales", {"date_from": "2026-11-08", "date_to": "2026-11-07"}), ("summary", {"date_from": "2025-01-01", "date_to": "2026-11-07"}), ("summary", {"date_from": "0001-01-01"}), ("summary", {"date_from": "2026-11-08", "date_to": "2026-11-07"})])
def test_history_and_summary_dates_pagination_and_sort_bounds(auth_client, pos_world, path, params):
    response = auth_client.get(f"/api/pos/{path}", headers=pos_world.admin_headers, params=params)
    assert response.status_code == 422, response.text


def test_pos_never_populates_imported_history_or_updates_serving_snapshots(auth_client, pos_world):
    w = pos_world
    protected = (HistoricalSale, MLModelVersion, MLModelRelease, MLModelActivationEvent, MLForecastRun, MLForecastPoint, MLReorderAssessment)
    # Original current-store rows live outside this transaction's UUID scope;
    # root live verification compares their complete row and artifact hashes.
    before = {model: w.session.execute(select(model.__table__).where(model.store_id == w.auth.store.id)).all() for model in protected}
    receive(auth_client, w)
    sale = post_sale(auth_client, w)
    post_return(auth_client, w, sale, restock=False)
    after = {model: w.session.execute(select(model.__table__).where(model.store_id == w.auth.store.id)).all() for model in protected}
    assert before == after


def test_low_stock_and_out_of_stock_alerts_reflect_committed_sale_and_return(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="11")
    sale = post_sale(auth_client, w, quantity="11")
    assert stock(auth_client, w)["status"] == "OUT_OF_STOCK"
    response = auth_client.get("/api/inventory/alerts", headers=w.admin_headers, params={"kind": "out_of_stock"})
    assert w.milk.id in {row["product_id"] for row in response.json()["items"]}
    post_return(auth_client, w, sale, quantity="2")
    assert stock(auth_client, w)["status"] == "LOW_STOCK"
    reconciliation(auth_client, w)


@pytest.mark.parametrize("mysql_code", [1205, 1213])
def test_mysql_retryable_failure_rolls_back_whole_attempt_then_commits_exactly_one_sale(auth_client, pos_world, mysql_code):
    w = pos_world
    receive(auth_client, w, quantity="5")
    attempts = []

    def fail_first_allocation(mapper, connection, target):
        if target.store_id != w.auth.store.id:
            return
        attempts.append(target.sale_item_id)
        if len(attempts) == 1:
            raise OperationalError("Synthetic retry boundary", {}, Exception(mysql_code, "private synthetic driver message"))

    event.listen(PosSaleBatchAllocation, "before_insert", fail_first_allocation)
    try:
        sale = post_sale(auth_client, w)
    finally:
        event.remove(PosSaleBatchAllocation, "before_insert", fail_first_allocation)
    assert len(attempts) == 2
    assert count(w, PosSale) == count(w, PosSaleItem) == count(w, PosSaleBatchAllocation) == 1
    assert count(w, StockMovement) == 2 and stock(auth_client, w)["on_hand_stock"] == "4.000"
    assert sale["total"] == "10.01"
    reconciliation(auth_client, w)


def test_exhausted_transaction_retry_is_bounded_and_safe_same_intent_can_retry_later(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w, quantity="5")
    attempts = []

    def fail_all_allocations(mapper, connection, target):
        if target.store_id == w.auth.store.id:
            attempts.append(target.sale_item_id)
            raise OperationalError("Synthetic retry exhaustion", {}, Exception(1213, "private synthetic driver message"))

    payload = sale_payload(w)
    event.listen(PosSaleBatchAllocation, "before_insert", fail_all_allocations)
    try:
        response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    finally:
        event.remove(PosSaleBatchAllocation, "before_insert", fail_all_allocations)
    assert response.status_code == 503 and "TRANSACTION_BUSY" in response.text
    assert "private synthetic" not in response.text and len(attempts) == 3
    assert count(w, PosSale) == 0 and stock(auth_client, w)["on_hand_stock"] == "5.000"
    post_sale(auth_client, w, payload)
    assert count(w, PosSale) == 1 and stock(auth_client, w)["on_hand_stock"] == "4.000"


def test_nonretryable_database_operational_failure_is_not_replayed_automatically(auth_client, pos_world):
    w = pos_world
    receive(auth_client, w)
    attempts = []

    def fail_connection(mapper, connection, target):
        if target.store_id == w.auth.store.id:
            attempts.append(target.sale_item_id)
            raise OperationalError("Synthetic connection error", {}, Exception(2013, "private synthetic driver message"))

    event.listen(PosSaleBatchAllocation, "before_insert", fail_connection)
    try:
        response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=sale_payload(w))
    finally:
        event.remove(PosSaleBatchAllocation, "before_insert", fail_connection)
    assert response.status_code == 503 and len(attempts) == 1 and "private synthetic" not in response.text
    assert count(w, PosSale) == 0 and stock(auth_client, w)["on_hand_stock"] == "100.000"


def test_sale_total_and_aggregated_quantity_overflow_cannot_partially_commit(auth_client, pos_world):
    w = pos_world
    w.milk.selling_price = Decimal("9999999999.99")
    w.session.commit()
    receive(auth_client, w, quantity="2")
    payload = sale_payload(w, quantity="2", total="9999999999.99", cash="9999999999.99")
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422 and "TOTAL_OVERFLOW" in response.text
    payload["items"] = [{"product_id": w.milk.id, "quantity": "99999999999.999", "reviewed_unit_price": "9999999999.99"}, {"product_id": w.milk.id, "quantity": "0.001", "reviewed_unit_price": "9999999999.99"}]
    response = auth_client.post("/api/pos/sales", headers=w.cashier_headers, json=payload)
    assert response.status_code == 422 and "QUANTITY_OVERFLOW" in response.text
    assert count(w, PosSale) == 0 and count(w, StockMovement) == 1
    assert stock(auth_client, w)["on_hand_stock"] == "2.000"
