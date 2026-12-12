"""UUID-owned POS fixtures and exact HTTP payload helpers.

Rollback fixtures use the established outer transaction/savepoint boundary.
Committed concurrency fixtures are defined separately and guard every cleanup.
"""

from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.security import issue_access_token
from app.models import Category, Product, Role, StoreMembership, Supplier, User
from app.services import inventory


class PosWorld(SimpleNamespace):
    """Keep bearer credentials out of pytest fixture failure representations."""

    def __repr__(self):
        return "UUID-owned synthetic POS fixture (private authentication omitted)"


def authorization(user, store):
    return {"Authorization": f"Bearer {issue_access_token(user.id, store.id).token}"}


@pytest.fixture
def pos_world(auth_world):
    w = auth_world
    category = Category(store_id=w.store.id, name="UUID synthetic POS pantry")
    foreign_category = Category(store_id=w.other_store.id, name="UUID synthetic POS pantry")
    supplier = Supplier(store_id=w.store.id, name="UUID synthetic POS supplier")
    second_cashier = User(full_name="Synthetic second cashier", email=f"pos-cashier-{uuid4().hex}@example.test", password_hash="not-a-login-credential")
    w.session.add_all([category, foreign_category, supplier, second_cashier])
    w.session.flush()
    w.session.add(StoreMembership(store_id=w.store.id, user_id=second_cashier.id, role=Role.CASHIER))
    milk = Product(store_id=w.store.id, category_id=category.id, name="Synthetic fractional milk", sku="POS-0001", barcode="0000000000123", unit="litre", purchase_price=Decimal("5.00"), selling_price=Decimal("10.01"), minimum_stock=Decimal("10.000"))
    bread = Product(store_id=w.store.id, category_id=category.id, name="Synthetic bread", sku="POS-0002", barcode=None, unit="unit", purchase_price=Decimal("2.00"), selling_price=Decimal("3.25"), minimum_stock=Decimal("1.000"))
    inactive = Product(store_id=w.store.id, category_id=category.id, name="Synthetic inactive", sku="POS-INACTIVE", purchase_price=Decimal("1.00"), selling_price=Decimal("2.00"), is_active=False)
    foreign = Product(store_id=w.other_store.id, category_id=foreign_category.id, name="Synthetic foreign milk", sku="POS-0001", barcode="0000000000123", purchase_price=Decimal("5.00"), selling_price=Decimal("10.01"))
    w.session.add_all([milk, bread, inactive, foreign])
    w.session.flush()
    w.session.commit()
    return PosWorld(auth=w, session=w.session, category=category, supplier=supplier, milk=milk, bread=bread, inactive=inactive, foreign=foreign, second_cashier=second_cashier, admin_headers=authorization(w.admin, w.store), cashier_headers=authorization(w.cashier, w.store), other_cashier_headers=authorization(second_cashier, w.store), foreign_headers=authorization(w.outsider, w.other_store), today=inventory.local_date(w.store))


def receipt_payload(w, product=None, *, quantity="100.000", expiry=None, key=None, batch_number=None):
    product = product or w.milk
    return {"supplier_id": w.supplier.id, "idempotency_key": key or f"pos-receive-{uuid4().hex}", "items": [{"product_id": product.id, "quantity_received": quantity, "purchase_cost": "1.00", "batch_number": batch_number or f"POS-{uuid4().hex}", "expiry_date": expiry.isoformat() if expiry is not None else None}]}


def receive(client, w, product=None, **kwargs):
    response = client.post("/api/inventory/receipts", headers=w.admin_headers, json=receipt_payload(w, product, **kwargs))
    assert response.status_code == 201, response.text
    return response.json()


def money(value):
    return format(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")


def sale_payload(w, *, product=None, quantity="1.000", cash="1000.00", key=None, items=None, total=None):
    product = product or w.milk
    lines = items if items is not None else [{"product_id": product.id, "quantity": quantity, "reviewed_unit_price": money(product.selling_price)}]
    if total is None:
        groups = {}
        for line in lines:
            identity = (line["product_id"], line["reviewed_unit_price"])
            groups[identity] = groups.get(identity, Decimal(0)) + Decimal(str(line["quantity"]))
        total = money(sum((Decimal(price) * amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for (_, price), amount in groups.items()))
    return {"idempotency_key": key or f"pos-sale-{uuid4().hex}", "items": lines, "reviewed_total": total, "cash_tendered": cash}


def post_sale(client, w, payload=None, *, headers=None, **kwargs):
    response = client.post("/api/pos/sales", headers=headers or w.cashier_headers, json=payload or sale_payload(w, **kwargs))
    assert response.status_code == 201, response.text
    return response.json()


def return_payload(sale, *, quantity="1.000", restock=True, condition=None, key=None, items=None):
    return {"idempotency_key": key or f"pos-return-{uuid4().hex}", "reason": "Explicit synthetic verification return", "items": items if items is not None else [{"sale_item_id": sale["items"][0]["id"], "quantity": quantity, "restock": restock, "condition": condition or ("SELLABLE" if restock else "DAMAGED")}]}


def post_return(client, w, sale, payload=None, **kwargs):
    response = client.post(f"/api/pos/sales/{sale['id']}/returns", headers=w.admin_headers, json=payload or return_payload(sale, **kwargs))
    assert response.status_code == 201, response.text
    return response.json()


def stock(client, w, product=None):
    response = client.get(f"/api/inventory/products/{(product or w.milk).id}/stock", headers=w.admin_headers)
    assert response.status_code == 200, response.text
    return response.json()


def count(w, model):
    return w.session.scalar(select(func.count()).select_from(model).where(model.store_id == w.auth.store.id))


def reconciliation(client, w):
    response = client.get("/api/inventory/reconciliation", headers=w.admin_headers, params={"discrepancies_only": False})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["consistent"] and body["discrepancy_count"] == 0 and body["unbatched_movement_count"] == 0
    assert all(item["difference"] == "0.000" for item in body["items"])
    return body
