"""Verify live Phase 3 through Vite using only this run's disposable records.

Credentials are random, held in memory, and never printed. Existing records and
authentication secrets are never changed. Run with all local services running.
"""

import secrets
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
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
    StockMovement,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.services.bootstrap import InitialAdminInput, initialize_admin


def login(email, password, code):
    return request("/api/auth/login", payload={
        "email": email, "password": password, "store_code": code,
    })["access_token"]


def summary(token, products, categories, suppliers):
    data = request("/api/dashboard/summary", token=token)
    assert data == {
        "active_products": products,
        "active_categories": categories,
        "active_suppliers": suppliers,
    }, "Store summary differs from committed catalog data"


def main() -> int:
    if get_settings().app_env != "development":
        print("Refusing disposable catalog verification outside APP_ENV=development.")
        return 1
    suffix = uuid4().hex
    admin_email = f"p3-admin-{suffix}@example.com"
    cashier_email = f"p3-cashier-{suffix}@example.com"
    password = "Aa7!" + secrets.token_urlsafe(32)
    cashier_password = "Bb8!" + secrets.token_urlsafe(32)
    codes = [f"P3VERIFY-A-{suffix.upper()}", f"P3VERIFY-B-{suffix.upper()}"]
    stores = {}
    users = {}
    created = {Product: set(), Supplier: set(), Category: set()}
    exit_code = 1
    stage = "temporary store initialization"
    try:
        for code in codes:
            with get_session_factory()() as session, session.begin():
                result = initialize_admin(session, InitialAdminInput(
                    store_code=code, store_name="Temporary Phase 3 verification",
                    full_name="Temporary Phase 3 admin", email=admin_email,
                    password=password,
                ))
                assert result.created_store and result.created_membership
                assert result.created_user is (not users)
                if users:
                    assert result.user_id in users
                stores[result.store_id] = code
                users[result.user_id] = admin_email
        store_a = next(iter(stores))
        token_a = login(admin_email, password, codes[0])
        token_b = login(admin_email, password, codes[1])
        stage = "category, supplier and product creation"
        categories = []
        suppliers = []
        products = []
        for token in [token_a, token_b]:
            category = request("/api/categories", token=token, expected=201, payload={
                "name": "Dairy", "description": "Temporary verification category", "is_active": True,
            })
            categories.append(category)
            created[Category].add(category["id"])
            supplier = request("/api/suppliers", token=token, expected=201, payload={
                "name": "Temporary Dairy Supplier", "phone": "+92 300 1234567",
                "email": "contact@example.com", "address": "Temporary verification address",
                "is_active": True,
            })
            suppliers.append(supplier)
            created[Supplier].add(supplier["id"])
            product = request("/api/products", token=token, expected=201, payload={
                "name": "Milk 1 Liter", "sku": "MILK-001", "barcode": "00896400000001",
                "category_id": category["id"], "description": "Temporary verification product",
                "purchase_price": "250.00", "selling_price": "280.00",
                "minimum_stock": "10.000", "unit": "pcs", "is_active": True,
            })
            products.append(product)
            created[Product].add(product["id"])
            assert product["barcode"] == "00896400000001"
            assert product["category_name"] == "Dairy"
        summary(token_a, 1, 1, 1)
        summary(token_b, 1, 1, 1)
        print("PASS real Dairy, Milk 1 Liter and supplier creation; per-store keys and summary counts.")

        stage = "updates, search, pagination and committed persistence"
        updated = request(f"/api/products/{products[0]['id']}", token=token_a, method="PATCH", payload={
            "selling_price": "285.50",
        })
        assert updated["selling_price"] == "285.50"
        assert updated["purchase_price"] == "250.00"
        request(f"/api/categories/{categories[0]['id']}", token=token_a, method="PATCH", payload={
            "description": "Updated verification category",
        })
        request(f"/api/suppliers/{suppliers[0]['id']}", token=token_a, method="PATCH", payload={
            "address": "Updated verification address",
        })
        query = urlencode({"search": "milk", "page": 1, "page_size": 1, "sort_by": "name", "sort_order": "asc"})
        listed = request("/api/products?" + query, token=token_a)
        assert listed["total"] == 1 and listed["total_pages"] == 1
        assert [item["id"] for item in listed["items"]] == [products[0]["id"]]
        with get_session_factory()() as session:
            saved = session.get(Product, products[0]["id"])
            assert saved.selling_price == Decimal("285.50") and saved.barcode == "00896400000001"
            assert saved.category_id == categories[0]["id"] and saved.store_id == store_a
        print("PASS category/supplier/product edits, exact Decimal price persistence, search and pagination.")

        stage = "cross-store isolation"
        for resource, record in [("categories", categories[1]), ("products", products[1]), ("suppliers", suppliers[1])]:
            request(f"/api/{resource}/{record['id']}", token=token_a, expected=404)
            request(f"/api/{resource}/{record['id']}", token=token_a, expected=404, method="PATCH", payload={"name": "Forbidden update"})
            request(f"/api/{resource}/{record['id']}", token=token_a, expected=404, method="DELETE")
        request("/api/products", token=token_a, expected=404, payload={
            "name": "Invalid cross-store category", "sku": "FORBIDDEN-001",
            "category_id": categories[1]["id"], "purchase_price": "1.00",
            "selling_price": "2.00", "minimum_stock": "0.000", "unit": "pcs",
        })
        assert request(f"/api/products/{products[1]['id']}", token=token_b)["selling_price"] == "280.00"
        print("PASS foreign record read/update/deactivation and category-assignment isolation.")

        stage = "cashier permissions"
        cashier = request("/api/admin/users", token=token_a, expected=201, payload={
            "full_name": "Temporary Phase 3 cashier", "email": cashier_email,
            "password": cashier_password,
        })
        users[cashier["id"]] = cashier_email
        cashier_token = login(cashier_email, cashier_password, codes[0])
        assert request("/api/auth/me", token=cashier_token)["role"] == "CASHIER"
        assert request("/api/products", token=cashier_token)["items"][0]["id"] == products[0]["id"]
        assert request("/api/categories", token=cashier_token)["items"][0]["id"] == categories[0]["id"]
        request(f"/api/products/{products[0]['id']}", token=cashier_token, expected=403,
                method="PATCH", payload={"selling_price": "1.00"})
        request(f"/api/categories/{categories[0]['id']}", token=cashier_token, expected=403, method="DELETE")
        request("/api/suppliers", token=cashier_token, expected=403)
        request("/api/dashboard/summary", token=cashier_token, expected=403)
        print("PASS Cashier active-catalog reads and enforced Admin-only modifications/supplier access.")

        stage = "safe deactivation and absence of inventory side effects"
        for resource, record in [("products", products[0]), ("categories", categories[0]), ("suppliers", suppliers[0])]:
            inactive = request(f"/api/{resource}/{record['id']}", token=token_a, method="DELETE")
            assert inactive["is_active"] is False
        assert request("/api/products", token=cashier_token)["total"] == 0
        assert request("/api/categories", token=cashier_token)["total"] == 0
        request(f"/api/products/{products[0]['id']}", token=cashier_token, expected=404)
        summary(token_a, 0, 0, 0)
        summary(token_b, 1, 1, 1)
        with get_session_factory()() as session:
            assert session.get(Product, products[0]["id"]).category_id == categories[0]["id"]
            assert session.get(Category, categories[0]["id"]) is not None
            assert session.get(Supplier, suppliers[0]["id"]) is not None
            for cls in [InventoryBatch, StockMovement]:
                assert session.scalar(select(func.count()).select_from(cls).where(cls.store_id.in_(stores))) == 0
        print("PASS deactivation retains references, updates real counts, and creates no inventory transactions.")
        exit_code = 0
    except Exception:  # noqa: BLE001 - never print credential-bearing responses or DB exceptions
        print(f"FAIL live Phase 3 verification at {stage}; sensitive details suppressed.", file=sys.stderr)
    finally:
        if stores:
            try:
                with get_session_factory()() as session, session.begin():
                    for store_id, code in stores.items():
                        store = session.get(Store, store_id)
                        assert store is not None and store.code == code
                    for cls in [Product, Supplier, Category]:
                        actual = set(session.scalars(select(cls.id).where(cls.store_id.in_(stores))))
                        assert actual == created[cls], "Unexpected catalog records; cleanup stopped"
                    for cls in [InventoryBatch, StockMovement]:
                        assert session.scalar(select(func.count()).select_from(cls).where(cls.store_id.in_(stores))) == 0
                    for user_id, email in users.items():
                        user = session.get(User, user_id)
                        assert user is not None and user.email == email
                        assert session.scalar(select(func.count()).select_from(StoreMembership).where(
                            StoreMembership.user_id == user_id, StoreMembership.store_id.not_in(stores)
                        )) == 0
                    for cls in [Product, Supplier, Category]:
                        session.execute(delete(cls).where(cls.id.in_(created[cls]), cls.store_id.in_(stores)))
                    session.execute(delete(StoreMembership).where(
                        StoreMembership.store_id.in_(stores), StoreMembership.user_id.in_(users)
                    ))
                    session.execute(delete(User).where(User.id.in_(users)))
                    session.execute(delete(Store).where(Store.id.in_(stores), Store.code.in_(stores.values())))
                print("Cleaned up only this run's temporary catalog, memberships, users and stores.")
            except Exception:  # noqa: BLE001 - retain records rather than bypass cleanup safety checks
                print("Safe cleanup could not complete; review only P3VERIFY- records.", file=sys.stderr)
                exit_code = 1
        close_database()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
