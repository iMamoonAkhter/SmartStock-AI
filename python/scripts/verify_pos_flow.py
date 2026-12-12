"""Development-only real HTTP cash POS verification with UUID-owned fixtures.

All pre-existing stores, including demo/test imports, remain read-only. Random
credentials stay in memory. Pause for a project API restart to verify durability.
"""

import argparse
import hashlib
import json
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.database import Base, close_database, get_session_factory
from app.ml.data import atomic_json
from app.models import Store, StoreMembership, User
from app.services.bootstrap import InitialAdminInput, initialize_admin
from app.services.inventory import store_zone

PROJECT = Path(__file__).resolve().parents[2]


def require(condition):
    if not condition:
        raise RuntimeError("Verification or fixture ownership proof failed.")


def existing_snapshot(store_ids=(), user_ids=()):
    """Preserve every existing business row without a private baseline file."""
    result = {}
    with get_session_factory()() as session:
        for name, table in Base.metadata.tables.items():
            query = select(table)
            if store_ids and "store_id" in table.c:
                query = query.where(table.c.store_id.not_in(store_ids))
            if name == "stores" and store_ids:
                query = query.where(table.c.id.not_in(store_ids))
            if name == "users" and user_ids:
                query = query.where(table.c.id.not_in(user_ids))
            rows = sorted([dict(r._mapping) for r in session.execute(query)], key=lambda r: str(r.get("id", r)))
            result[name] = {"count": len(rows), "sha256": hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-url", default="http://127.0.0.1:55173", choices=["http://127.0.0.1:55173"])
    parser.add_argument("--pause-for-restart", action="store_true")
    options = parser.parse_args()
    if get_settings().app_env != "development" or sys.flags.optimize:
        print("Run only nonoptimized development verification.")
        return 1
    nonce = uuid4().hex
    codes = [f"P8VERIFY-{letter}-{nonce.upper()}" for letter in ("A", "B")]
    emails = [f"p8-{role}-{nonce}@example.com" for role in ("admin", "cashier1", "cashier2")]
    passwords = ["Aa7!" + secrets.token_urlsafe(32) for _ in emails]
    stores, users, expected = {}, set(), {name: set() for name in Base.metadata.tables}
    result = {"label": "SYNTHETIC Phase8 code verification, not a real-world pilot", "checks": []}
    evidence = PROJECT / "data/processed" / f"phase8-live-evidence-{nonce}.json"
    original, stage, outcome = existing_snapshot(), "isolated fixture creation", 1
    result["preserved_table_count"] = len(original)

    def call(path, *, token=None, payload=None, method=None, expected_status=200):
        headers = {"Accept": "application/json", "Origin": "http://localhost:55173"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        request = Request(options.frontend_url + path, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as error:
            response = error
        with response:
            content = response.read(500_000)
            require(b"password_hash" not in content)
            body = json.loads(content)
            allowed = {expected_status} if isinstance(expected_status, int) else expected_status
            if response.status not in allowed:
                result["http_failure"] = {"path": path.split("?")[0], "status": response.status,
                                          "code": body.get("code") if isinstance(body, dict) else None}
                raise RuntimeError("Unexpected live HTTP status; sensitive body suppressed.")
            return (response.status, body) if not isinstance(expected_status, int) else body

    def passed(label):
        result["checks"].append(label)
        print("PASS " + label, flush=True)

    def remember_receipt(document):
        expected["stock_receipts"].add(document["id"])
        for line in document["items"]:
            expected["stock_receipt_items"].add(line["id"])
            expected["inventory_batches"].add(line["batch_id"])
            expected["stock_movements"].add(line["movement_id"])
        return document

    def remember_sale(document):
        expected["pos_sales"].add(document["id"])
        for line in document["items"]:
            expected["pos_sale_items"].add(line["id"])
            for allocation in line["allocations"]:
                expected["pos_sale_batch_allocations"].add(allocation["id"])
                expected["stock_movements"].add(allocation["movement_id"])
        return document

    def remember_return(document):
        expected["pos_returns"].add(document["id"])
        for line in document["items"]:
            expected["pos_return_items"].add(line["id"])
            for allocation in line["allocations"]:
                expected["pos_return_allocations"].add(allocation["id"])
                if allocation["movement_id"] is not None:
                    expected["stock_movements"].add(allocation["movement_id"])
        return document

    try:
        for code in codes:
            with get_session_factory()() as session, session.begin():
                created = initialize_admin(session, InitialAdminInput(store_code=code,
                    store_name="SYNTHETIC Phase8 checkout verification", full_name="Synthetic POS admin",
                    email=emails[0], password=passwords[0]))
                require(created.created_store and created.created_membership)
                require(created.created_user is (not users))
                stores[created.store_id] = code
                users.add(created.user_id)
        store_a = next(iter(stores))
        tokens = [call("/api/auth/login", payload={"email": emails[0], "password": passwords[0], "store_code": code})["access_token"] for code in codes]
        admin, foreign_admin = tokens
        cashier_tokens = []
        for index in (1, 2):
            cashier = call("/api/admin/users", token=admin, expected_status=201,
                           payload={"full_name": f"Synthetic POS cashier {index}", "email": emails[index], "password": passwords[index]})
            users.add(cashier["id"])
            cashier_tokens.append(call("/api/auth/login", payload={"email": emails[index], "password": passwords[index], "store_code": codes[0]})["access_token"])
        cashier, other_cashier = cashier_tokens
        with get_session_factory()() as session:
            expected["store_memberships"] = set(session.scalars(select(StoreMembership.id).where(StoreMembership.store_id.in_(stores))))
            today = datetime.now(UTC).astimezone(store_zone(session.get(Store, store_a))).date()
        products = []
        for index, token in enumerate(tokens):
            category = call("/api/categories", token=token, expected_status=201, payload={"name": "SYNTHETIC Phase8 category"})
            expected["categories"].add(category["id"])
            product = call("/api/products", token=token, expected_status=201, payload={
                "category_id": category["id"], "sku": f"SYNTHETIC-P8-{index}", "barcode": "0008964" + nonce[:16] + str(index),
                "name": "SYNTHETIC Phase8 grocery", "unit": "kg", "purchase_price": "1.00", "selling_price": "2.00", "minimum_stock": "35.000"})
            expected["products"].add(product["id"])
            products.append(product)
        product = products[0]
        supplier = call("/api/suppliers", token=admin, expected_status=201, payload={"name": "SYNTHETIC Phase8 supplier"})
        expected["suppliers"].add(supplier["id"])
        receipt = remember_receipt(call("/api/inventory/receipts", token=admin, expected_status=201, payload={
            "supplier_id": supplier["id"], "idempotency_key": "p8-stock-" + nonce,
            "items": [{"product_id": product["id"], "quantity_received": quantity, "purchase_cost": "1.00",
                       "batch_number": f"SYNTHETIC-P8-{index}", "expiry_date": (today + timedelta(days=days)).isoformat()}
                      for index, quantity, days in [(0, "50.000", 2), (1, "100.000", 10)]]}))
        stock_path = f"/api/inventory/products/{product['id']}/stock"
        require(call(stock_path, token=admin)["on_hand_stock"] == "150.000")
        scanned = call("/api/pos/catalog/search?" + urlencode({"query": product["barcode"], "exact": "true"}), token=cashier)
        require(scanned["total"] == 1 and scanned["items"][0]["barcode"] == product["barcode"])
        quote = call("/api/pos/sales/quote", token=cashier,
                     payload={"items": [{"product_id": product["id"], "quantity": "60.000"}]})
        require(quote["total"] == "120.00" and quote["tax"] == "0.00")
        sale_intent = {"idempotency_key": "p8-sale-" + nonce, "items": [{"product_id": product["id"], "quantity": "60.000", "reviewed_unit_price": "2.00"}],
                       "reviewed_total": quote["total"], "cash_tendered": "200.00"}
        stage = "real cash sale with two-batch FEFO"
        sale = remember_sale(call("/api/pos/sales", token=cashier, payload=sale_intent, expected_status=201))
        require(sale["total"] == "120.00" and sale["change"] == "80.00" and sale["source_kind"] == "POS_LIVE")
        allocations = sale["items"][0]["allocations"]
        require([a["quantity"] for a in allocations] == ["50.000", "10.000"])
        require([a["batch_id"] for a in allocations] == [line["batch_id"] for line in receipt["items"]])
        require(call(stock_path, token=admin)["on_hand_stock"] == "90.000")
        require(call("/api/pos/sales", token=cashier, payload=sale_intent) == sale)
        require(call("/api/pos/sales/recover?" + urlencode({"idempotency_key": sale_intent["idempotency_key"]}), token=cashier)["id"] == sale["id"])
        call("/api/pos/sales", token=cashier, payload=sale_intent | {"cash_tendered": "201.00"}, expected_status=409)
        call(f"/api/pos/sales/{sale['id']}", token=foreign_admin, expected_status=404)
        call(f"/api/pos/sales/{sale['id']}", token=other_cashier, expected_status=404)
        call("/api/pos/sales/quote", token=cashier, expected_status=404,
             payload={"items": [{"product_id": products[1]["id"], "quantity": "1.000"}]})
        passed("cashier scan preserves leading zeros; 60-unit sale spans FEFO 50+10, leaves90; replay/conflict/store/own-receipt rules")
        result["sale"] = sale

        stage = "audited sellable and damaged cash returns"
        return_path = f"/api/pos/sales/{sale['id']}/returns"
        return_intent = {"idempotency_key": "p8-return-" + nonce, "reason": "SYNTHETIC owned return " + nonce,
                         "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "10.000", "restock": True, "condition": "SELLABLE"}]}
        call(return_path, token=cashier, payload=return_intent, expected_status=403)
        returned = remember_return(call(return_path, token=admin, payload=return_intent, expected_status=201))
        require(returned["refund_amount"] == "20.00" and call(stock_path, token=admin)["on_hand_stock"] == "100.000")
        require(call(return_path, token=admin, payload=return_intent) == returned)
        damaged = remember_return(call(return_path, token=admin, expected_status=201, payload=return_intent | {
            "idempotency_key": "p8-damaged-" + nonce,
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "5.000", "restock": False, "condition": "DAMAGED"}]}))
        require(damaged["refund_amount"] == "10.00" and all(a["movement_id"] is None for a in damaged["items"][0]["allocations"]))
        require(call(stock_path, token=admin)["on_hand_stock"] == "100.000")
        require(call("/api/pos/sales", token=cashier, payload=sale_intent) == sale)
        result["returns"] = [returned, damaged]
        passed("10-unit sellable cash return restores100; damaged5 refunds without restock; ADMIN-only and original checkout replay unchanged")

        stage = "real parallel HTTP last-stock race"
        barrier = Barrier(2)
        def race(token):
            intent = {"idempotency_key": "p8-race-" + uuid4().hex,
                      "items": [{"product_id": product["id"], "quantity": "70.000", "reviewed_unit_price": "2.00"}],
                      "reviewed_total": "140.00", "cash_tendered": "200.00"}
            barrier.wait(timeout=15)
            return call("/api/pos/sales", token=token, payload=intent, expected_status={201, 409})
        with ThreadPoolExecutor(max_workers=2) as executor:
            replies = list(executor.map(race, cashier_tokens))
        require(sorted(status for status, _ in replies) == [201, 409])
        winner = remember_sale(next(body for status, body in replies if status == 201))
        require(call(stock_path, token=admin)["on_hand_stock"] == "30.000")
        damage = call("/api/inventory/adjustments", token=admin, expected_status=201, payload={
            "idempotency_key": "p8-damage-" + nonce, "product_id": product["id"], "movement_type": "DAMAGE",
            "quantity_change": "-5.000", "reason": "SYNTHETIC fixture damage " + nonce})
        expected["stock_adjustments"].add(damage["id"])
        expected["stock_movements"].update(m["id"] for m in damage["movements"])
        stock = call(stock_path, token=admin)
        require(stock["on_hand_stock"] == "25.000" and stock["is_low_stock"])
        reconciliation = call("/api/inventory/reconciliation?discrepancies_only=false", token=admin)
        require(reconciliation["consistent"] and reconciliation["discrepancy_count"] == 0)
        summary_path = "/api/pos/summary?" + urlencode({"date_from": today.isoformat(), "date_to": today.isoformat()})
        summary = call(summary_path, token=admin)
        require(summary["sale_count"] == 2 and summary["gross_sales"] == "260.00"
                and summary["refund_amount"] == "30.00" and summary["net_sales"] == "230.00")
        require(summary["sold_units"] == "130.000" and summary["returned_units"] == "15.000" and summary["net_units"] == "115.000")
        call("/api/pos/summary", token=cashier, expected_status=403)
        require(existing_snapshot(stores, users) == original)
        result.update(race_statuses=[status for status, _ in replies], race_sale=winner, stock=stock,
                      reconciliation=reconciliation, summary=summary, original_business_tables_unchanged_during_pos=True)
        passed("parallel70-unit checkouts on100 allow exactlyone; damage/low-stock/reconciliation and POS-only gross260/refund30/net230 are exact")

        stage = "API restart durability"
        persisted = call(f"/api/pos/sales/{sale['id']}", token=cashier)
        if options.pause_for_restart:
            print("RESTART_READY: restart only this project's FastAPI, then send Enter.", flush=True)
            require(bool(sys.stdin.readline()))
        require(call(f"/api/pos/sales/{sale['id']}", token=cashier) == persisted)
        require(call("/api/pos/sales", token=cashier, payload=sale_intent) == sale)
        require(call(summary_path, token=admin) == summary)
        require(call(stock_path, token=admin)["on_hand_stock"] == "25.000")
        require(existing_snapshot(stores, users) == original)
        result["restart_checked"] = options.pause_for_restart
        passed("saved receipt/returns/summary and original idempotent checkout replay survive FastAPI restart" if options.pause_for_restart else "durable readback passed; restart not requested")
        outcome = 0
    except Exception as error:  # noqa: BLE001 - never print request credentials or private rows
        result["failure"] = {"stage": stage, "error_type": type(error).__name__}
        print(f"FAIL at {stage} ({type(error).__name__}); sensitive details suppressed.", file=sys.stderr, flush=True)
    finally:
        if stores:
            try:
                with get_session_factory()() as session, session.begin():
                    actual_stores = session.scalars(select(Store).where(Store.id.in_(stores))).all()
                    require(len(actual_stores) == len(stores) and all(s.code == stores[s.id] and s.name == "SYNTHETIC Phase8 checkout verification" for s in actual_stores))
                    actual_users = session.scalars(select(User).where(User.id.in_(users))).all()
                    require(len(actual_users) == len(users) and {u.email for u in actual_users} <= set(emails))
                    require(not session.scalars(select(StoreMembership).where(StoreMembership.user_id.in_(users), StoreMembership.store_id.not_in(stores))).all())
                    require(all(m.user_id in users for m in session.scalars(select(StoreMembership).where(StoreMembership.store_id.in_(stores)))))
                    tables = [t for t in reversed(Base.metadata.sorted_tables) if "store_id" in t.c]
                    for table in tables:
                        rows = list(session.execute(select(table).where(table.c.store_id.in_(stores))).mappings())
                        require({r["id"] for r in rows} == expected[table.name])
                        if "created_by_user_id" in table.c:
                            require(all(r["created_by_user_id"] in users for r in rows))
                        if table.name == "stock_movements":
                            require(all(r["batch_id"] in expected["inventory_batches"] and r["product_id"] in expected["products"] for r in rows))
                    # All row-ownership proofs finish before any destructive action.
                    for table in tables:
                        session.execute(delete(table).where(table.c.store_id.in_(stores)))
                    session.execute(delete(User).where(User.id.in_(users), User.email.in_(emails)))
                    session.execute(delete(Store).where(Store.id.in_(stores), Store.code.in_(codes)))
                result["cleanup"] = "Only exact UUID-owned fixture rows removed; no existing test/demo data touched"
                print("Cleaned only this invocation's proven UUID-owned synthetic records.", flush=True)
            except Exception as error:  # noqa: BLE001 - retain anything whose ownership is uncertain
                result["cleanup"] = "INCOMPLETE: uncertain fixtures retained; " + type(error).__name__
                print("Cleanup proof failed; fixtures retained for review.", file=sys.stderr, flush=True)
                outcome = 1
        result["final_original_tables_match"] = existing_snapshot() == original
        if not result["final_original_tables_match"]:
            outcome = 1
        result["success"] = outcome == 0
        atomic_json(evidence, result)
        print("Evidence:", evidence.name, flush=True)
        close_database()
    return outcome


if __name__ == "__main__":
    raise SystemExit(main())
