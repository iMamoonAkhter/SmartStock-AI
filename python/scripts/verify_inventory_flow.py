"""Verify Phase 4 through Vite with UUID-owned temporary records only.

Random credentials stay in memory. Cleanup checks ownership and exact IDs before
removing this invocation's disposable test documents, never business history.
"""

import secrets
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, select
from verify_auth_flow import request

from app.core.config import get_settings
from app.core.database import close_database, get_session_factory
from app.models import (
    Category,
    InventoryBatch,
    Product,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockReceiptItem,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.services.bootstrap import InitialAdminInput, initialize_admin


def require_owned(condition: bool) -> None:
    """Cleanup guards must remain active even if Python assertions are disabled."""
    if not condition:
        raise RuntimeError("Verification ownership check failed; records retained.")


def main() -> int:
    if get_settings().app_env != "development":
        print("Refusing temporary inventory verification outside APP_ENV=development.")
        return 1
    if sys.flags.optimize:
        print("Run verification without Python optimization so all checks execute.")
        return 1
    suffix = uuid4().hex
    email = f"p4-admin-{suffix}@example.com"
    cashier_email = f"p4-cashier-{suffix}@example.com"
    password = "Aa7!" + secrets.token_urlsafe(32)
    cashier_password = "Bb8!" + secrets.token_urlsafe(32)
    codes = [f"P4VERIFY-A-{suffix.upper()}", f"P4VERIFY-B-{suffix.upper()}"]
    stores, users = {}, {}
    models = [StockAdjustment, StockReceiptItem, StockMovement, InventoryBatch,
              StockReceipt, Product, Supplier, Category]
    created = {model: set() for model in models}
    stage, exit_code = "temporary store initialization", 1

    def remember_receipt(receipt):
        created[StockReceipt].add(receipt["id"])
        for item in receipt["items"]:
            created[StockReceiptItem].add(item["id"])
            created[InventoryBatch].add(item["batch_id"])
            created[StockMovement].add(item["movement_id"])
        return receipt

    def receive(token, supplier, items, key):
        return remember_receipt(request("/api/inventory/receipts", token=token,
            expected=201, payload={"supplier_id": supplier, "items": items,
                "supplier_invoice_number": f"VERIFY-{suffix}", "idempotency_key": key}))

    def adjust(token, payload):
        result = request("/api/inventory/adjustments", token=token, expected=201, payload=payload)
        created[StockAdjustment].add(result["id"])
        for movement in result["movements"]:
            created[StockMovement].add(movement["id"])
        if result["quantity_change"].startswith("-") is False:
            created[InventoryBatch].add(result["batch_id"])
        return result

    try:
        tokens, catalogs = [], []
        for code in codes:
            with get_session_factory()() as session, session.begin():
                result = initialize_admin(session, InitialAdminInput(
                    store_code=code, store_name="Temporary Phase 4 verification",
                    full_name="Temporary inventory admin", email=email, password=password))
                require_owned(result.created_store and result.created_membership)
                require_owned(result.created_user is (not users))
                if users:
                    require_owned(result.user_id in users)
                stores[result.store_id], users[result.user_id] = code, email
            token = request("/api/auth/login", payload={
                "email": email, "password": password, "store_code": code})["access_token"]
            tokens.append(token)
            category = request("/api/categories", token=token, expected=201,
                               payload={"name": "Temporary Dairy"})
            created[Category].add(category["id"])
            supplier = request("/api/suppliers", token=token, expected=201,
                               payload={"name": "Temporary inventory supplier"})
            created[Supplier].add(supplier["id"])
            products = []
            for name, sku in [("Temporary Milk 1 Liter", "P4-MILK"), ("Temporary Bread", "P4-BREAD")]:
                product = request("/api/products", token=token, expected=201, payload={
                    "name": name, "sku": sku, "category_id": category["id"],
                    "purchase_price": "250.00", "selling_price": "280.00",
                    "minimum_stock": "150.000", "unit": "pcs"})
                created[Product].add(product["id"])
                products.append(product)
            catalogs.append({"supplier": supplier, "products": products})
        token_a, token_b = tokens
        milk, bread = catalogs[0]["products"]
        supplier = catalogs[0]["supplier"]["id"]
        stock_url = f"/api/inventory/products/{milk['id']}/stock"
        assert request(stock_url, token=token_a)["status"] == "NOT_INITIALIZED"
        today = date.fromisoformat(request("/api/inventory/summary", token=token_a)["store_date"])
        stage = "stock receiving and exact persistence"
        items = [{"product_id": milk["id"], "quantity_received": "50.000",
                  "purchase_cost": "255.00", "batch_number": "MILK-A",
                  "expiry_date": (today + timedelta(days=3)).isoformat()}]
        key = f"verify-receipt-a-{suffix}"
        first = receive(token_a, supplier, items, key)
        second = receive(token_a, supplier, [{**items[0], "quantity_received": "100.000",
            "batch_number": "MILK-B", "expiry_date": (today + timedelta(days=30)).isoformat()}],
            f"verify-receipt-b-{suffix}")
        assert first["total_cost"] == "12750.00" and second["total_cost"] == "25500.00"
        assert request(stock_url, token=token_a)["on_hand_stock"] == "150.000"
        batches = request(f"/api/inventory/products/{milk['id']}/batches", token=token_a)
        assert batches["total"] == 2
        with get_session_factory()() as session:
            batch = session.get(InventoryBatch, first["items"][0]["batch_id"])
            assert batch.received_quantity == batch.remaining_quantity == Decimal("50.000")
            line = session.get(StockReceiptItem, first["items"][0]["id"])
            assert line.purchase_cost == Decimal("255.00")
        print("PASS real receipts: Batch A 50 + Batch B 100 = 150, exact purchase costs and persisted audit references.")

        stage = "damage, retries and audit consistency"
        damage_payload = {"product_id": milk["id"], "batch_id": first["items"][0]["batch_id"],
            "quantity_change": "-5.000", "movement_type": "DAMAGE",
            "reason": "Temporary verification damaged packaging", "idempotency_key": f"verify-damage-{suffix}"}
        damage = adjust(token_a, damage_payload)
        assert request(stock_url, token=token_a)["on_hand_stock"] == "145.000"
        assert request("/api/inventory/adjustments", token=token_a, expected=201,
                       payload=damage_payload) == damage
        assert receive(token_a, supplier, items, key) == first
        assert request(stock_url, token=token_a)["on_hand_stock"] == "145.000"
        request("/api/inventory/receipts", token=token_a, expected=409, payload={
            "supplier_id": supplier, "items": [{**items[0], "quantity_received": "51.000"}],
            "supplier_invoice_number": f"VERIFY-{suffix}", "idempotency_key": key})
        history = request(f"/api/inventory/movements?product_id={milk['id']}", token=token_a)
        assert history["total"] == 3
        assert {row["movement_type"] for row in history["items"]} == {"RECEIPT", "DAMAGE"}
        assert request("/api/inventory/reconciliation", token=token_a)["consistent"] is True
        print("PASS damage -5 = 145, exact receipt/adjustment retries, changed-payload conflict and ledger reconciliation.")

        stage = "multi-line expiry and boundary behavior"
        expiry_receipt = receive(token_a, supplier, [
            {"product_id": bread["id"], "quantity_received": "3.000", "purchase_cost": "10.25",
             "batch_number": "BREAD-EXPIRED", "expiry_date": (today - timedelta(days=1)).isoformat()},
            {"product_id": bread["id"], "quantity_received": "2.000", "purchase_cost": "10.25",
             "batch_number": "BREAD-TODAY", "expiry_date": today.isoformat()},
        ], f"verify-multi-{suffix}")
        bread_stock = request(f"/api/inventory/products/{bread['id']}/stock", token=token_a)
        assert (bread_stock["on_hand_stock"], bread_stock["expired_stock"], bread_stock["sellable_stock"]) == ("5.000", "3.000", "2.000")
        assert request("/api/inventory/alerts?kind=expired", token=token_a)["total"] == 1
        assert request("/api/inventory/alerts?kind=expiring_3", token=token_a)["total"] == 2
        assert request("/api/inventory/alerts?kind=low_stock", token=token_a)["total"] == 2
        adjust(token_a, {"product_id": bread["id"], "batch_id": expiry_receipt["items"][0]["batch_id"],
            "quantity_change": "-3.000", "movement_type": "EXPIRY_DISPOSAL",
            "reason": "Temporary verification expired disposal", "idempotency_key": f"verify-dispose-{suffix}"})
        summary = request("/api/inventory/summary", token=token_a)
        assert (summary["on_hand_units"], summary["sellable_units"], summary["expired_units"]) == ("147.000", "147.000", "0.000")
        assert summary["recently_received_units"] == "155.000"
        assert request("/api/inventory/reconciliation", token=token_a)["consistent"] is True
        print("PASS atomic multi-line receipt, expired exclusion, expiry-today boundary, alerts and authorized disposal.")

        stage = "authorization and store isolation"
        other = catalogs[1]
        request(stock_url, token=token_b, expected=404)
        request(f"/api/inventory/receipts/{first['id']}", token=token_b, expected=404)
        request(f"/api/inventory/products/{milk['id']}/batches", token=token_b, expected=404)
        request("/api/inventory/receipts", token=token_a, expected=404, payload={
            "supplier_id": other["supplier"]["id"], "items": items, "idempotency_key": f"verify-foreign-{suffix}"})
        assert request("/api/inventory/movements", token=token_b)["total"] == 0
        assert request("/api/inventory/summary", token=token_b)["on_hand_units"] == "0.000"
        cashier = request("/api/admin/users", token=token_a, expected=201, payload={
            "full_name": "Temporary inventory cashier", "email": cashier_email, "password": cashier_password})
        users[cashier["id"]] = cashier_email
        cashier_token = request("/api/auth/login", payload={"email": cashier_email,
            "password": cashier_password, "store_code": codes[0]})["access_token"]
        assert request(stock_url, token=cashier_token)["on_hand_stock"] == "145.000"
        request("/api/inventory/receipts", token=cashier_token, expected=403, payload={
            "supplier_id": supplier, "items": items, "idempotency_key": f"verify-cashier-{suffix}"})
        request("/api/inventory/adjustments", token=cashier_token, expected=403, payload=damage_payload)
        request("/api/inventory/movements", token=cashier_token, expected=403)
        request(f"/api/products/{milk['id']}", token=token_a, method="PATCH", payload={"selling_price": "285.50"})
        assert request(f"/api/products/{milk['id']}", token=token_a)["selling_price"] == "285.50"
        print("PASS current-store reads/counts, foreign ownership denial, CASHIER mutation denial and existing product editing.")
        exit_code = 0
    except Exception:  # noqa: BLE001 - never print credential-bearing responses or DB exceptions
        print(f"FAIL live Phase 4 verification at {stage}; sensitive details suppressed.", file=sys.stderr)
    finally:
        if stores:
            try:
                with get_session_factory()() as session, session.begin():
                    for store_id, code in stores.items():
                        store = session.get(Store, store_id)
                        require_owned(store is not None and store.code == code)
                    for model in models:
                        actual = set(session.scalars(select(model.id).where(model.store_id.in_(stores))))
                        require_owned(actual == created[model])
                    for user_id, expected_email in users.items():
                        user = session.get(User, user_id)
                        require_owned(user is not None and user.email == expected_email)
                        require_owned(session.scalar(select(func.count()).select_from(StoreMembership).where(
                            StoreMembership.user_id == user_id, StoreMembership.store_id.not_in(stores))) == 0)
                    memberships = session.scalars(select(StoreMembership).where(StoreMembership.store_id.in_(stores))).all()
                    require_owned(all(row.user_id in users for row in memberships))
                    for model in models:
                        session.execute(delete(model).where(model.store_id.in_(stores), model.id.in_(created[model])))
                    session.execute(delete(StoreMembership).where(StoreMembership.store_id.in_(stores), StoreMembership.user_id.in_(users)))
                    session.execute(delete(User).where(User.id.in_(users)))
                    session.execute(delete(Store).where(Store.id.in_(stores), Store.code.in_(stores.values())))
                print("Cleaned up only this run's UUID-owned temporary inventory documents, catalog and identities.")
            except Exception:  # noqa: BLE001 - preserve records if ownership or FK checks fail
                print("Safe cleanup stopped; preserve and review only this run's P4VERIFY- store records.", file=sys.stderr)
                exit_code = 1
        close_database()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
