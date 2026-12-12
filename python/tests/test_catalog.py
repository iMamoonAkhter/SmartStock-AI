"""Phase 3 real-MySQL API regressions, using rollback-only temporary stores.

The shared auth fixtures bind requests to one savepoint-aware Session inside an
outer transaction. No test commits into, truncates, or deletes development data.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event, func, select

from app.core.security import issue_access_token
from app.models import Category, InventoryBatch, Product, Role, StockMovement, Supplier

pytestmark = pytest.mark.integration


@pytest.fixture
def catalog_world(auth_world):
    w = auth_world
    categories = [
        Category(store_id=w.store.id, name="Dairy", description="Cold goods"),
        Category(store_id=w.store.id, name="Pantry"),
        Category(store_id=w.store.id, name="Archived category", is_active=False),
        Category(store_id=w.other_store.id, name="Dairy"),
    ]
    suppliers = [
        Supplier(store_id=w.store.id, name="Local supplier", email="local@example.com", phone="+923001234567"),
        Supplier(store_id=w.store.id, name="Archived supplier", is_active=False),
        Supplier(store_id=w.other_store.id, name="Foreign supplier", email="foreign@example.com"),
    ]
    w.session.add_all(categories + suppliers)
    w.session.flush()
    products = [
        Product(store_id=w.store.id, category_id=categories[0].id, name="Milk 1 Liter", sku="MILK-001", barcode="000896400000001", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"), minimum_stock=Decimal("10.000"), unit="pcs"),
        Product(store_id=w.store.id, category_id=categories[1].id, name="Archived rice", sku="RICE-001", purchase_price=Decimal("100.00"), selling_price=Decimal("120.00"), is_active=False),
        Product(store_id=w.other_store.id, category_id=categories[3].id, name="Milk 1 Liter", sku="MILK-001", barcode="000896400000001", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00")),
    ]
    w.session.add_all(products)
    w.session.flush()
    return SimpleNamespace(
        auth=w, session=w.session, dairy=categories[0], pantry=categories[1],
        inactive_category=categories[2], foreign_category=categories[3],
        supplier=suppliers[0], inactive_supplier=suppliers[1], foreign_supplier=suppliers[2],
        milk=products[0], inactive_product=products[1], foreign_product=products[2],
    )


def product_payload(world, **changes):
    return {
        "name": "Butter 250g", "sku": "BUTTER-001", "barcode": "000123456789",
        "category_id": world.dairy.id, "description": "Unsalted",
        "purchase_price": "350.25", "selling_price": "390.50",
        "minimum_stock": "2.125", "unit": "pcs", "is_active": True,
    } | changes


def supplier_payload(**changes):
    return {"name": "Fresh Foods", "email": "fresh@example.com", "phone": "+92 301 2345678", "address": "Lahore", "is_active": True} | changes


def assert_page(response, total, page=1, page_size=20):
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "page", "page_size", "total", "total_pages"}
    assert body["total"] == total
    assert body["page"] == page
    assert body["page_size"] == page_size
    assert body["total_pages"] == (total + page_size - 1) // page_size
    return body["items"]


def test_category_create_read_update_and_safe_deactivation(auth_client, catalog_world, admin_headers):
    w = catalog_world
    created = auth_client.post("/api/categories", headers=admin_headers, json={"name": "  Fresh produce  ", "description": "  Seasonal  "})
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["name"] == "Fresh produce" and row["description"] == "Seasonal"
    assert row["store_id"] == w.auth.store.id and row["is_active"] is True
    assert row["created_at"] and row["updated_at"]
    path = f"/api/categories/{row['id']}"
    assert auth_client.get(path, headers=admin_headers).json() == row
    changed = auth_client.patch(path, headers=admin_headers, json={"name": "Produce", "description": None})
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Produce" and changed.json()["description"] is None
    for _ in range(2):
        disabled = auth_client.delete(path, headers=admin_headers)
        assert disabled.status_code == 200 and disabled.json()["is_active"] is False
    stored = w.session.get(Category, row["id"])
    assert stored is not None and stored.is_active is False


def test_duplicate_category_is_409_and_next_transaction_succeeds(auth_client, catalog_world, admin_headers):
    for payload in ({"name": "  dairy  "}, {"name": "Dairy"}):
        duplicate = auth_client.post("/api/categories", headers=admin_headers, json=payload)
        assert duplicate.status_code == 409, duplicate.text
        assert "sql" not in duplicate.text.lower() and "traceback" not in duplicate.text.lower()
    changed = auth_client.patch(f"/api/categories/{catalog_world.pantry.id}", headers=admin_headers, json={"name": "DAIRY"})
    assert changed.status_code == 409
    assert auth_client.post("/api/categories", headers=admin_headers, json={"name": "Bakery"}).status_code == 201
    assert catalog_world.session.get(Category, catalog_world.pantry.id).name == "Pantry"


def test_supplier_create_read_update_and_soft_delete(auth_client, catalog_world, admin_headers):
    created = auth_client.post("/api/suppliers", headers=admin_headers, json=supplier_payload(name="  Fresh Foods  ", email="FRESH@EXAMPLE.COM"))
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["name"] == "Fresh Foods" and row["email"] == "fresh@example.com"
    assert row["store_id"] == catalog_world.auth.store.id
    path = f"/api/suppliers/{row['id']}"
    assert auth_client.get(path, headers=admin_headers).json() == row
    changed = auth_client.patch(path, headers=admin_headers, json={"name": "Fresh Foods Ltd", "phone": "+1 (202) 555-0147", "address": None, "email": None})
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Fresh Foods Ltd"
    assert changed.json()["email"] is None and changed.json()["address"] is None
    for _ in range(2):
        disabled = auth_client.delete(path, headers=admin_headers)
        assert disabled.status_code == 200 and disabled.json()["is_active"] is False
    assert catalog_world.session.get(Supplier, row["id"]) is not None


def test_supplier_duplicate_policy_uses_store_name_and_normalized_contacts(auth_client, catalog_world, admin_headers):
    assert auth_client.post("/api/suppliers", headers=admin_headers, json=supplier_payload()).status_code == 201
    duplicate = auth_client.post("/api/suppliers", headers=admin_headers, json=supplier_payload(name=" fresh foods ", email="FRESH@EXAMPLE.COM", phone="+92 (301) 234-5678"))
    assert duplicate.status_code == 409, duplicate.text
    different = auth_client.post("/api/suppliers", headers=admin_headers, json=supplier_payload(phone="+92 302 2345678"))
    assert different.status_code == 201
    changed = auth_client.patch(f"/api/suppliers/{different.json()['id']}", headers=admin_headers, json={"phone": "+923012345678"})
    assert changed.status_code == 409
    assert auth_client.post("/api/suppliers", headers=admin_headers, json={"name": "No contacts"}).status_code == 201
    assert auth_client.post("/api/suppliers", headers=admin_headers, json={"name": " no contacts "}).status_code == 409
    assert auth_client.post("/api/suppliers", headers=admin_headers, json={"name": "Recovery supplier"}).status_code == 201


def test_product_create_decimal_persistence_details_update_and_no_stock_effect(auth_client, catalog_world, admin_headers):
    w = catalog_world
    created = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, name="  Butter 250g  ", sku=" butter-001 "))
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["name"] == "Butter 250g" and row["sku"] == "BUTTER-001"
    assert row["barcode"] == "000123456789"
    assert row["purchase_price"] == "350.25" and row["selling_price"] == "390.50"
    assert row["minimum_stock"] == "2.125" and row["category_name"] == "Dairy"
    assert "current_stock" not in row
    path = f"/api/products/{row['id']}"
    assert auth_client.get(path, headers=admin_headers).json() == row
    changed = auth_client.patch(path, headers=admin_headers, json={"selling_price": "400.99", "barcode": None, "description": None, "category_id": w.pantry.id})
    assert changed.status_code == 200, changed.text
    assert changed.json()["selling_price"] == "400.99"
    assert changed.json()["category_name"] == "Pantry"
    assert changed.json()["barcode"] is None and changed.json()["description"] is None
    stored = w.session.get(Product, row["id"])
    assert stored.selling_price == Decimal("400.99")
    assert w.session.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.store_id == w.auth.store.id)) == 0
    assert w.session.scalar(select(func.count()).select_from(InventoryBatch).where(InventoryBatch.store_id == w.auth.store.id)) == 0


@pytest.mark.parametrize("field,value", [("sku", " milk-001 "), ("barcode", "000896400000001")])
def test_duplicate_product_keys_conflict_and_recovery(auth_client, catalog_world, admin_headers, field, value):
    w = catalog_world
    duplicate = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, **{field: value}))
    assert duplicate.status_code == 409, duplicate.text
    changed = auth_client.patch(f"/api/products/{w.inactive_product.id}", headers=admin_headers, json={field: value})
    assert changed.status_code == 409
    assert auth_client.post("/api/products", headers=admin_headers, json=product_payload(w)).status_code == 201
    assert w.session.get(Product, w.inactive_product.id).sku == "RICE-001"


@pytest.mark.parametrize("failure,expected_status", [("unique", 409), ("constraint", 503)])
def test_actual_database_failure_rolls_back_and_next_write_recovers(auth_client, catalog_world, admin_headers, failure, expected_status):
    w = catalog_world
    # Release the fixture's savepoint into its still-open outer transaction so a
    # request rollback cannot erase the login fixtures. Teardown rolls it all back.
    assert auth_client.post("/api/categories", headers=admin_headers, json={"name": "Before failure"}).status_code == 201
    triggered = []

    def simulate_race_or_constraint(session, flush_context, instances):
        # Inject only after HTTP/service validation, immediately before a real
        # MySQL INSERT. This exercises SQLAlchemy's failed-transaction state.
        for item in session.new:
            if isinstance(item, Product) and item.name == "Failure candidate":
                triggered.append(True)
                if failure == "unique":
                    item.sku = "MILK-001"
                else:
                    item.purchase_price = Decimal("-1.00")

    event.listen(w.session, "before_flush", simulate_race_or_constraint)
    try:
        response = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, name="Failure candidate"))
    finally:
        event.remove(w.session, "before_flush", simulate_race_or_constraint)
    assert triggered == [True]
    assert response.status_code == expected_status, response.text
    assert "traceback" not in response.text.lower() and "insert into" not in response.text.lower()
    assert w.session.is_active
    assert w.session.scalar(select(func.count()).select_from(Product).where(Product.store_id == w.auth.store.id)) == 2
    assert auth_client.post("/api/products", headers=admin_headers, json=product_payload(w)).status_code == 201


@pytest.mark.parametrize("resource,attribute,optional_fields", [
    ("categories", "dairy", ["description"]),
    ("suppliers", "supplier", ["phone", "email", "address"]),
    ("products", "milk", ["barcode", "description"]),
])
def test_optional_text_can_be_cleared_with_null_or_blank(auth_client, catalog_world, admin_headers, resource, attribute, optional_fields):
    path = f"/api/{resource}/{getattr(catalog_world, attribute).id}"
    for value in (None, "   "):
        response = auth_client.patch(path, headers=admin_headers, json={field: value for field in optional_fields})
        assert response.status_code == 200, response.text
        assert all(response.json()[field] is None for field in optional_fields)


@pytest.mark.parametrize("field,value", [
    ("purchase_price", "-0.01"), ("selling_price", "-1"),
    ("purchase_price", "1.001"), ("selling_price", "10000000000"),
    ("purchase_price", "NaN"), ("selling_price", "Infinity"),
    ("purchase_price", "not-money"), ("selling_price", True),
    ("purchase_price", 1.25), ("selling_price", 280.0),
    ("minimum_stock", "-0.001"), ("minimum_stock", "0.0001"),
    ("minimum_stock", "100000000000"), ("minimum_stock", "Infinity"),
    ("minimum_stock", False), ("minimum_stock", 0.5),
])
def test_invalid_financial_and_quantity_values_rejected_on_create_and_patch(auth_client, catalog_world, admin_headers, field, value):
    w = catalog_world
    for method, path, data in [
        ("post", "/api/products", product_payload(w, **{field: value})),
        ("patch", f"/api/products/{w.milk.id}", {field: value}),
    ]:
        response = getattr(auth_client, method)(path, headers=admin_headers, json=data)
        assert response.status_code == 422, response.text
    assert w.session.get(Product, w.milk.id).selling_price == Decimal("280.00")


def test_product_money_accepts_integer_zero_and_exact_database_limits(auth_client, catalog_world, admin_headers):
    w = catalog_world
    response = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, purchase_price=0, selling_price="9999999999.99", minimum_stock="99999999999.999"))
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["purchase_price"] == "0.00" and row["selling_price"] == "9999999999.99"
    assert row["minimum_stock"] == "99999999999.999"


@pytest.mark.parametrize("changes", [{"barcode": 12345}, {"barcode": True}, {"sku": " "}, {"name": " "}, {"unit": " "}, {"is_active": "false"}, {"category_id": True}, {"category_id": None}])
def test_malformed_product_data_rejected(auth_client, catalog_world, admin_headers, changes):
    response = auth_client.post("/api/products", headers=admin_headers, json=product_payload(catalog_world, **changes))
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("resource,changes", [
    ("categories", {"name": " "}), ("categories", {"name": "x" * 151}),
    ("categories", {"description": "x" * 2001}),
    ("suppliers", {"email": "not-an-email"}), ("suppliers", {"phone": "telephone"}),
    ("suppliers", {"phone": "1" * 33}), ("suppliers", {"address": "x" * 2001}),
])
def test_category_and_supplier_validation(auth_client, catalog_world, admin_headers, resource, changes):
    payload = {"name": "New category"} if resource == "categories" else supplier_payload()
    response = auth_client.post(f"/api/{resource}", headers=admin_headers, json=payload | changes)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("resource,attribute", [("categories", "dairy"), ("suppliers", "supplier"), ("products", "milk")])
def test_empty_patch_null_required_and_owner_injection_rejected(auth_client, catalog_world, admin_headers, resource, attribute):
    path = f"/api/{resource}/{getattr(catalog_world, attribute).id}"
    for payload in ({}, {"name": None}, {"is_active": None}):
        response = auth_client.patch(path, headers=admin_headers, json=payload)
        assert response.status_code == 422, response.text
    create = product_payload(catalog_world) if resource == "products" else {"name": "New name"}
    for extra in ({"store_id": catalog_world.auth.other_store.id}, {"id": 123}, {"user_id": 123}, {"role": "ADMIN"}):
        assert auth_client.patch(path, headers=admin_headers, json={"name": "Attempt"} | extra).status_code == 422
        assert auth_client.post(f"/api/{resource}", headers=admin_headers, json=create | extra).status_code == 422


@pytest.mark.parametrize("field", ["sku", "category_id", "purchase_price", "selling_price", "minimum_stock", "unit"])
def test_product_required_patch_fields_cannot_be_cleared(auth_client, catalog_world, admin_headers, field):
    response = auth_client.patch(f"/api/products/{catalog_world.milk.id}", headers=admin_headers, json={field: None})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("category_attribute", ["foreign_category", "missing"])
def test_product_category_must_exist_in_current_store(auth_client, catalog_world, admin_headers, category_attribute):
    category_id = getattr(catalog_world, category_attribute).id if category_attribute != "missing" else 2147483647
    response = auth_client.post("/api/products", headers=admin_headers, json=product_payload(catalog_world, category_id=category_id))
    assert response.status_code == 404, response.text
    response = auth_client.patch(f"/api/products/{catalog_world.milk.id}", headers=admin_headers, json={"category_id": category_id})
    assert response.status_code == 404
    assert catalog_world.session.get(Product, catalog_world.milk.id).category_id == catalog_world.dairy.id


def test_inactive_category_blocks_new_product_but_does_not_block_unrelated_edits(auth_client, catalog_world, admin_headers):
    w = catalog_world
    new = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, category_id=w.inactive_category.id))
    assert new.status_code in {409, 422}, new.text
    assert auth_client.delete(f"/api/categories/{w.dairy.id}", headers=admin_headers).status_code == 200
    edit = auth_client.patch(f"/api/products/{w.milk.id}", headers=admin_headers, json={"selling_price": "281.00"})
    assert edit.status_code == 200, edit.text
    assert auth_client.delete(f"/api/products/{w.milk.id}", headers=admin_headers).status_code == 200
    activation = auth_client.patch(f"/api/products/{w.milk.id}", headers=admin_headers, json={"is_active": True})
    assert activation.status_code in {409, 422}, activation.text
    assert auth_client.patch(f"/api/products/{w.milk.id}", headers=admin_headers, json={"category_id": w.pantry.id, "is_active": True}).status_code == 200


@pytest.mark.parametrize("resource,foreign_attribute", [("categories", "foreign_category"), ("suppliers", "foreign_supplier"), ("products", "foreign_product")])
def test_foreign_and_missing_ids_are_indistinguishable_and_cannot_be_modified(auth_client, catalog_world, admin_headers, resource, foreign_attribute):
    row = getattr(catalog_world, foreign_attribute)
    old_name, old_active = row.name, row.is_active
    for method, body in [("get", None), ("patch", {"name": "Attempted takeover"}), ("delete", None)]:
        responses = []
        for row_id in (row.id, 2147483647):
            kwargs = {"headers": admin_headers}
            if body is not None:
                kwargs["json"] = body
            response = getattr(auth_client, method)(f"/api/{resource}/{row_id}", **kwargs)
            assert response.status_code == 404, response.text
            responses.append(response.json())
        assert responses[0] == responses[1]
    catalog_world.session.refresh(row)
    assert row.name == old_name and row.is_active == old_active


@pytest.mark.parametrize("resource,expected,foreign_attribute", [("categories", 3, "foreign_category"), ("suppliers", 2, "foreign_supplier"), ("products", 2, "foreign_product")])
def test_lists_and_counts_are_store_scoped(auth_client, catalog_world, admin_headers, resource, expected, foreign_attribute):
    items = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers), expected)
    assert all(item["store_id"] == catalog_world.auth.store.id for item in items)
    assert getattr(catalog_world, foreign_attribute).id not in {item["id"] for item in items}


def test_identical_category_product_keys_and_supplier_contacts_allowed_across_stores(auth_client, catalog_world, admin_headers):
    w = catalog_world
    token = issue_access_token(w.auth.outsider.id, w.auth.other_store.id)
    headers = {"Authorization": f"Bearer {token.token}"}
    assert auth_client.post("/api/categories", headers=headers, json={"name": "Pantry"}).status_code == 201
    supplier = {"name": w.supplier.name, "email": w.supplier.email, "phone": w.supplier.phone}
    assert auth_client.post("/api/suppliers", headers=headers, json=supplier).status_code == 201
    for current_headers, category_id in [(admin_headers, w.dairy.id), (headers, w.foreign_category.id)]:
        result = auth_client.post("/api/products", headers=current_headers, json=product_payload(w, category_id=category_id))
        assert result.status_code == 201, result.text


@pytest.mark.parametrize("resource,search,expected", [
    ("categories", "DAIR", "Dairy"),
    ("suppliers", "local@", "Local supplier"),
    ("suppliers", "92300", "Local supplier"),
    ("products", "Milk", "Milk 1 Liter"),
    ("products", "milk-001", "Milk 1 Liter"),
    ("products", "0008964", "Milk 1 Liter"),
])
def test_search_fields_and_scoped_counts(auth_client, catalog_world, admin_headers, resource, search, expected):
    items = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"search": search}), 1)
    assert items[0]["name"] == expected


@pytest.mark.parametrize("resource", ["categories", "suppliers", "products"])
def test_search_percent_and_underscore_are_literal(auth_client, catalog_world, admin_headers, resource):
    name = "Special %_ goods"
    payload = product_payload(catalog_world, name=name) if resource == "products" else {"name": name}
    assert auth_client.post(f"/api/{resource}", headers=admin_headers, json=payload).status_code == 201
    for search in ("%", "_", "%_"):
        items = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"search": search}), 1)
        assert items[0]["name"] == name


@pytest.mark.parametrize("resource", ["categories", "suppliers", "products"])
def test_pagination_filters_and_no_matches(auth_client, catalog_world, admin_headers, resource):
    total = 3 if resource == "categories" else 2
    one = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"page_size": 1}), total, page_size=1)
    two = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"page_size": 1, "page": 2}), total, page=2, page_size=1)
    assert one[0]["id"] != two[0]["id"]
    assert assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"page_size": 1, "page": total + 1}), total, page=total + 1, page_size=1) == []
    inactive = assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"is_active": "false"}), 1)
    assert inactive[0]["is_active"] is False
    assert assert_page(auth_client.get(f"/api/{resource}", headers=admin_headers, params={"search": "no-such-record"}), 0) == []


def test_product_category_filter_is_scoped_and_counted(auth_client, catalog_world, admin_headers):
    w = catalog_world
    items = assert_page(auth_client.get("/api/products", headers=admin_headers, params={"category_id": w.dairy.id}), 1)
    assert items[0]["id"] == w.milk.id
    items = assert_page(auth_client.get("/api/products", headers=admin_headers, params={"category_id": w.foreign_category.id}), 0)
    assert items == []


def test_product_sorting_is_allowlisted_and_ties_have_stable_pagination(auth_client, catalog_world, admin_headers):
    w = catalog_world
    ids = []
    for index in range(3):
        result = auth_client.post("/api/products", headers=admin_headers, json=product_payload(w, name="Same name", sku=f"SORT-{index}", barcode=None))
        assert result.status_code == 201
        ids.append(result.json()["id"])
    observed = []
    for page in (1, 2, 3):
        items = assert_page(auth_client.get("/api/products", headers=admin_headers, params={"search": "Same name", "sort_by": "name", "sort_order": "asc", "page_size": 1, "page": page}), 3, page=page, page_size=1)
        observed.append(items[0]["id"])
    assert observed == sorted(ids)
    ordered = assert_page(auth_client.get("/api/products", headers=admin_headers, params={"sort_by": "selling_price", "sort_order": "desc"}), 5)
    amounts = [Decimal(item["selling_price"]) for item in ordered]
    assert amounts == sorted(amounts, reverse=True)


@pytest.mark.parametrize("params", [{"page": 0}, {"page": "999999999999999999999999999999"}, {"page_size": 0}, {"page_size": 101}, {"sort_by": "name; DROP TABLE users"}, {"sort_order": "random"}, {"search": "x" * 201}])
@pytest.mark.parametrize("resource", ["categories", "suppliers", "products"])
def test_invalid_query_parameters_rejected(auth_client, catalog_world, admin_headers, resource, params):
    response = auth_client.get(f"/api/{resource}", headers=admin_headers, params=params)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("path", ["/api/categories", "/api/products", "/api/suppliers", "/api/categories/1", "/api/products/1", "/api/suppliers/1", "/api/dashboard/summary"])
def test_catalog_requires_authentication(auth_client, path):
    assert auth_client.get(path).status_code == 401


@pytest.mark.parametrize("resource,active_attribute,inactive_attribute", [("categories", "dairy", "inactive_category"), ("products", "milk", "inactive_product")])
def test_cashier_reads_only_active_categories_and_products(auth_client, catalog_world, cashier_headers, resource, active_attribute, inactive_attribute):
    expected = 2 if resource == "categories" else 1
    for params in ({}, {"is_active": "false"}, {"is_active": "true"}):
        items = assert_page(auth_client.get(f"/api/{resource}", headers=cashier_headers, params=params), expected)
        assert all(item["is_active"] for item in items)
    active = getattr(catalog_world, active_attribute)
    inactive = getattr(catalog_world, inactive_attribute)
    assert auth_client.get(f"/api/{resource}/{active.id}", headers=cashier_headers).status_code == 200
    assert auth_client.get(f"/api/{resource}/{inactive.id}", headers=cashier_headers).status_code == 404


@pytest.mark.parametrize("resource,attribute", [("categories", "dairy"), ("products", "milk"), ("suppliers", "supplier")])
def test_cashier_cannot_modify_any_catalog_resource(auth_client, catalog_world, cashier_headers, resource, attribute):
    row = getattr(catalog_world, attribute)
    payload = product_payload(catalog_world) if resource == "products" else {"name": "Forbidden"}
    assert auth_client.post(f"/api/{resource}", headers=cashier_headers, json=payload).status_code == 403
    assert auth_client.patch(f"/api/{resource}/{row.id}", headers=cashier_headers, json={"name": "Forbidden"}).status_code == 403
    assert auth_client.delete(f"/api/{resource}/{row.id}", headers=cashier_headers).status_code == 403
    catalog_world.session.refresh(row)
    assert row.name != "Forbidden" and row.is_active is True


def test_suppliers_and_dashboard_are_admin_only_and_recheck_current_role(auth_client, catalog_world, admin_headers, cashier_headers):
    w = catalog_world
    paths = ["/api/suppliers", f"/api/suppliers/{w.supplier.id}", "/api/dashboard/summary"]
    for path in paths:
        assert auth_client.get(path, headers=cashier_headers).status_code == 403
        assert auth_client.get(path, headers=admin_headers).status_code == 200
    w.auth.admin_membership.role = Role.CASHIER
    w.session.flush()
    for path in paths:
        assert auth_client.get(path, headers=admin_headers).status_code == 403
    assert auth_client.patch(f"/api/products/{w.milk.id}", headers=admin_headers, json={"name": "Forbidden"}).status_code == 403
    assert auth_client.get("/api/auth/me", headers=admin_headers).json()["role"] == "CASHIER"


def test_soft_deactivation_preserves_historical_references_and_does_not_generate_movements(auth_client, catalog_world, admin_headers):
    w = catalog_world
    batch = InventoryBatch(store_id=w.auth.store.id, product_id=w.milk.id, supplier_id=w.supplier.id, received_quantity=Decimal("2.000"), remaining_quantity=Decimal("2.000"))
    w.session.add(batch)
    w.session.flush()
    movement = StockMovement(store_id=w.auth.store.id, product_id=w.milk.id, batch_id=batch.id, movement_type="TEST-HISTORY", quantity_change=Decimal("2.000"), created_by_user_id=w.auth.admin.id)
    w.session.add(movement)
    w.session.flush()
    for resource, row in [("products", w.milk), ("suppliers", w.supplier), ("categories", w.dairy)]:
        for _ in range(2):
            response = auth_client.delete(f"/api/{resource}/{row.id}", headers=admin_headers)
            assert response.status_code == 200 and response.json()["is_active"] is False
        assert w.session.get(type(row), row.id) is not None
    w.session.refresh(batch)
    w.session.refresh(movement)
    assert batch.product_id == w.milk.id and batch.supplier_id == w.supplier.id
    assert batch.remaining_quantity == Decimal("2.000")
    assert movement.product_id == w.milk.id and movement.batch_id == batch.id
    assert w.session.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.store_id == w.auth.store.id)) == 1
    assert w.session.scalar(select(func.count()).select_from(InventoryBatch).where(InventoryBatch.store_id == w.auth.store.id)) == 1


def test_dashboard_counts_only_active_current_store_records_and_updates_after_writes(auth_client, catalog_world, admin_headers):
    w = catalog_world
    response = auth_client.get("/api/dashboard/summary", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"active_products": 1, "active_categories": 2, "active_suppliers": 1}
    assert auth_client.post("/api/products", headers=admin_headers, json=product_payload(w)).status_code == 201
    assert auth_client.post("/api/categories", headers=admin_headers, json={"name": "New category"}).status_code == 201
    assert auth_client.post("/api/suppliers", headers=admin_headers, json=supplier_payload()).status_code == 201
    assert auth_client.get("/api/dashboard/summary", headers=admin_headers).json() == {"active_products": 2, "active_categories": 3, "active_suppliers": 2}
    for resource, row in [("products", w.milk), ("categories", w.dairy), ("suppliers", w.supplier)]:
        assert auth_client.delete(f"/api/{resource}/{row.id}", headers=admin_headers).status_code == 200
    assert auth_client.get("/api/dashboard/summary", headers=admin_headers).json() == {"active_products": 1, "active_categories": 2, "active_suppliers": 1}


def test_existing_authentication_and_health_still_work_with_catalog(auth_client, catalog_world, admin_headers):
    w = catalog_world
    response = auth_client.post("/api/auth/login", json={"email": w.auth.admin.email, "password": w.auth.password, "store_code": w.auth.store.code})
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert auth_client.get("/api/auth/me", headers=headers).json()["role"] == "ADMIN"
    assert auth_client.get("/api/stores/current", headers=headers).json()["id"] == w.auth.store.id
    assert auth_client.get("/api/admin/users", headers=admin_headers).json()["total"] == 2
    assert auth_client.get("/api/products", headers=headers).status_code == 200
    assert auth_client.get("/api/health").json() == {"service": "smartstock-fastapi", "status": "ok"}
