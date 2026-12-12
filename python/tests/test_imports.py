"""Phase 5 real-MySQL import contracts and inventory safety regressions.

Ordinary HTTP requests use the shared outer-transaction fixture: every inserted
record is rolled back. Concurrency uses independent committed UUID-owned records
and guards the exact store/user identities before removing only those fixtures.
"""

import asyncio
import csv
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pymysql.err import OperationalError as MySQLOperationalError
from sqlalchemy import delete, event, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.database import Base, get_database_engine, get_database_session
from app.core.security import issue_access_token
from app.main import create_app
from app.models import (
    Category,
    InventoryBatch,
    Product,
    Role,
    StockMovement,
    Store,
    StoreMembership,
    Supplier,
    User,
)

pytestmark = pytest.mark.integration

PRODUCT_HEADERS = ["sku", "barcode", "name", "category", "purchase_price", "selling_price", "minimum_stock", "unit", "supplier"]
SALE_HEADERS = ["date", "invoice_number", "line_number", "sku", "barcode", "quantity", "unit_price", "discount", "on_promotion"]
SUPPLIER_HEADERS = ["name", "phone", "email", "address"]


def csv_bytes(headers, rows, *, bom=False):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig" if bom else "utf-8")


def product_row(**changes):
    row = dict(zip(PRODUCT_HEADERS, ["NEW-MILK", "000896400000001", "Milk 1 Liter", "Dairy", "250.00", "280.00", "10.000", "pcs", "Local distributor"], strict=True))
    return [dict(row, **changes)[field] for field in PRODUCT_HEADERS]


def sale_row(**changes):
    row = dict(zip(SALE_HEADERS, ["2026-01-01", "000INV-001", "1", "MILK-001", "000000001", "2.000", "280.00", "0.00", "false"], strict=True))
    return [dict(row, **changes)[field] for field in SALE_HEADERS]


def supplier_row(**changes):
    row = dict(zip(SUPPLIER_HEADERS, ["New distributor", "03001234567", "new@example.com", "Lahore"], strict=True))
    return [dict(row, **changes)[field] for field in SUPPLIER_HEADERS]


@pytest.fixture
def import_world(auth_world):
    w = auth_world
    local = Category(store_id=w.store.id, name="Dairy")
    foreign = Category(store_id=w.other_store.id, name="Dairy")
    supplier = Supplier(store_id=w.store.id, name="Local distributor", phone="03005555555")
    w.session.add_all([local, foreign, supplier])
    w.session.flush()
    milk = Product(store_id=w.store.id, category_id=local.id, name="Existing milk", sku="MILK-001", barcode="000000001", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"), minimum_stock=Decimal("5.000"), unit="pcs")
    bread = Product(store_id=w.store.id, category_id=local.id, name="Existing bread", sku="BREAD-001", barcode="000000002", purchase_price=Decimal("100.00"), selling_price=Decimal("150.00"))
    foreign_milk = Product(store_id=w.other_store.id, category_id=foreign.id, name="Foreign milk", sku="MILK-001", barcode="000000001", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"))
    w.session.add_all([milk, bread, foreign_milk])
    w.session.flush()
    batch = InventoryBatch(store_id=w.store.id, product_id=milk.id, supplier_id=supplier.id, received_quantity=Decimal("50.000"), remaining_quantity=Decimal("50.000"), batch_number="EXISTING-PHYSICAL")
    w.session.add(batch)
    w.session.flush()
    movement = StockMovement(store_id=w.store.id, product_id=milk.id, batch_id=batch.id, movement_type="RECEIPT", quantity_change=Decimal("50.000"), created_by_user_id=w.admin.id)
    w.session.add(movement)
    w.session.commit()  # releases only the savepoint; outer fixture still rolls back
    return SimpleNamespace(auth=w, session=w.session, category=local, supplier=supplier, milk=milk, bread=bread, foreign_product=foreign_milk, batch=batch, movement=movement)


def model(name):
    return Base.metadata.tables[name]


def count(w, name):
    table = model(name)
    return w.session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.auth.store.id))


def upload(client, headers, kind, content, *, filename="records.csv", mime="text/csv", source="store_export", expected=201):
    response = client.post("/api/imports/upload", headers=headers, data={"import_type": kind, "source_system": source}, files={"file": (filename, content, mime)})
    assert response.status_code == expected, response.text
    return response.json()


def detail(client, headers, item):
    response = client.get(f"/api/imports/{item['id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def preview(client, headers, item, **params):
    response = client.get(f"/api/imports/{item['id']}/preview", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def mapping(client, headers, item, *, expected=200, **changes):
    payload = {"columns": {name: name for name in item["columns"]}, "existing_policy": "skip", "allow_partial": False, "approved_categories": [], "product_mappings": {}, "rejected_rows": [], "date_format": "ISO"}
    payload.update(changes)
    response = client.post(f"/api/imports/{item['id']}/mapping", headers=headers, json=payload)
    assert response.status_code == expected, response.text
    return response.json()


def confirm(client, headers, item, *, expected=200):
    response = client.post(f"/api/imports/{item['id']}/confirm", headers=headers, json={"revision": item["revision"]})
    assert response.status_code == expected, response.text
    return response.json()


def no_stock_change(w):
    w.session.expire_all()
    assert count(w, "inventory_batches") == 1
    assert count(w, "stock_movements") == 1
    assert w.session.get(InventoryBatch, w.batch.id).remaining_quantity == Decimal("50.000")
    assert w.session.get(InventoryBatch, w.batch.id).received_quantity == Decimal("50.000")
    assert w.session.get(StockMovement, w.movement.id).quantity_change == Decimal("50.000")


def test_valid_product_preview_never_writes_business_records_then_confirmation_persists(auth_client, import_world, admin_headers):
    w = import_world
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row()], bom=True))
    assert item["total_rows"] == item["valid_rows"] == item["create_rows"] == 1
    assert item["status"] == "READY" and item["imported_rows"] == 0
    assert count(w, "products") == 2 and count(w, "categories") == 1
    rows = preview(auth_client, admin_headers, item)
    row = rows["items"][0]
    assert row["original"]["barcode"] == row["normalized"]["barcode"] == "000896400000001"
    assert row["action"] == "create" and row["status"] == "valid"
    completed = confirm(auth_client, admin_headers, item)
    assert completed["status"] == "COMPLETED" and completed["imported_rows"] == 1
    stored = w.session.scalar(select(Product).where(Product.store_id == w.auth.store.id, Product.sku == "NEW-MILK"))
    assert stored.name == "Milk 1 Liter" and stored.barcode == "000896400000001"
    assert stored.purchase_price == Decimal("250.00") and stored.selling_price == Decimal("280.00")
    assert stored.minimum_stock == Decimal("10.000") and stored.category_id == w.category.id
    no_stock_change(w)


@pytest.mark.parametrize("filename,mime,content", [
    ("records.exe", "application/octet-stream", b"MZexecutable"),
    ("records.xlsm", "application/vnd.ms-excel.sheet.macroEnabled.12", b"PKnot-a-sheet"),
    ("records.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"not-a-zip"),
    ("records.csv", "text/csv", b"MZ\x00executable\x00binary"),
    ("records.csv", "text/csv", "name\nSupplier".encode("utf-16")),
    ("records.csv", "text/csv", b"name\n\xff\xfe"),
    ("records.csv", "text/csv", b"name\n\x00binary"),
    ("records.csv", "text/csv", b""),
    ("records.csv", "text/csv", b'name,phone\n"unterminated,123'),
    ("records.csv", "text/csv", b"name,phone\nSupplier,123,extra\n"),
    ("records.csv", "text/csv", b"name,name\nA,B\n"),
])
def test_rejects_invalid_content_and_unsupported_files(auth_client, import_world, admin_headers, filename, mime, content):
    upload(auth_client, admin_headers, "suppliers", content, filename=filename, mime=mime, expected=422)
    assert count(import_world, "suppliers") == 1
    no_stock_change(import_world)


def test_csv_quoting_utf8_and_multiline_are_preserved(auth_client, import_world, admin_headers):
    content = csv_bytes(SUPPLIER_HEADERS, [supplier_row(name="Local, dairy", address="Lahore\nSecond floor – شمال")], bom=True)
    item = upload(auth_client, admin_headers, "suppliers", content)
    assert item["valid_rows"] == 1
    assert preview(auth_client, admin_headers, item)["items"][0]["normalized"]["address"] == "Lahore\nSecond floor – شمال"
    confirm(auth_client, admin_headers, item)
    stored = import_world.session.scalar(select(Supplier).where(Supplier.store_id == import_world.auth.store.id, Supplier.name == "Local, dairy"))
    assert stored.address == "Lahore\nSecond floor – شمال"


@pytest.mark.parametrize("filename", ["../products.csv", "..\\products.csv", "C:\\private\\products.csv", "folder/products.csv", "unsafe\x00.csv", "x" * 256 + ".csv"])
def test_uploaded_filenames_cannot_be_used_as_paths(auth_client, import_world, admin_headers, filename):
    from app.services.import_files import ImportInvalid, parse_file

    content = csv_bytes(PRODUCT_HEADERS, [product_row()])
    with pytest.raises(ImportInvalid):
        parse_file(filename, content, max_rows=10)
    # Multipart implementations normalize IE-style C:\ paths and encode NULs
    # before application parsing. Either reject or retain only that safe text;
    # an uploaded client filename is never used as a filesystem path.
    response = auth_client.post("/api/imports/upload", headers=admin_headers, data={"import_type": "products"}, files={"file": (filename, content, "text/csv")})
    assert response.status_code in {201, 422}, response.text
    if response.status_code == 201:
        stored_name = response.json()["original_filename"]
        assert not any(character in stored_name for character in ("/", "\\", "\x00"))
        assert "C:" not in stored_name and "private" not in stored_name
    assert count(import_world, "products") == 2


@pytest.mark.parametrize("source", ["", "x" * 65, "../secret", "company name", "name\nvalue"])
def test_invalid_source_identifiers_are_clear_validation_errors(auth_client, import_world, admin_headers, source):
    upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]), source=source, expected=422)


@pytest.mark.parametrize("column", ["store_id", "current_stock", "product_id", "remaining_quantity"])
def test_protected_operational_and_ownership_columns_rejected(auth_client, import_world, admin_headers, column):
    response = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS + [column], [product_row() + ["999"]]), expected=422)
    if column == "current_stock":
        assert "stock" in str(response).lower() and ("receiv" in str(response).lower() or "adjust" in str(response).lower())
    no_stock_change(import_world)


@pytest.mark.parametrize("kind,headers,rows", [
    ("products", ["sku", "name"], [["NEW", "Name"]]),
    ("suppliers", ["phone"], [["03001234567"]]),
    ("sales", ["date", "quantity"], [["2026-01-01", "2"]]),
])
def test_missing_required_columns_blocks_confirmation(auth_client, import_world, admin_headers, kind, headers, rows):
    item = upload(auth_client, admin_headers, kind, csv_bytes(headers, rows))
    assert item["status"] != "READY" or item["invalid_rows"]
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "historical_sales") == 0


@pytest.mark.parametrize("field,value", [
    ("purchase_price", "-1"), ("selling_price", "-0.01"),
    ("selling_price", "NaN"), ("selling_price", "Infinity"),
    ("selling_price", "1e3"), ("selling_price", "2.001"),
    ("selling_price", "10000000000.00"), ("selling_price", "invalid"),
    ("minimum_stock", "-1"), ("minimum_stock", "1.0001"),
    ("sku", ""), ("name", ""), ("category", ""),
    ("supplier", "Unknown distributor"),
])
def test_product_invalid_values_visible_and_no_writes(auth_client, import_world, admin_headers, field, value):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row(**{field: value})]))
    assert item["invalid_rows"] + item["unresolved_rows"] > 0
    row = preview(auth_client, admin_headers, item)["items"][0]
    assert row["errors"] or row["unresolved_category"] or row["unresolved_product"]
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "products") == 2
    no_stock_change(import_world)


def test_missing_category_requires_explicit_approval_and_approval_still_only_previews(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row(category="Bakery")]))
    assert item["unresolved_rows"] == 1
    assert preview(auth_client, admin_headers, item)["items"][0]["unresolved_category"] == "Bakery"
    confirm(auth_client, admin_headers, item, expected=422)
    item = mapping(auth_client, admin_headers, item, approved_categories=["Bakery"])
    assert item["valid_rows"] == 1 and item["create_rows"] == 1
    assert count(import_world, "categories") == 1
    confirm(auth_client, admin_headers, item)
    category = import_world.session.scalar(select(Category).where(Category.store_id == import_world.auth.store.id, Category.name == "Bakery"))
    product = import_world.session.scalar(select(Product).where(Product.store_id == import_world.auth.store.id, Product.sku == "NEW-MILK"))
    assert category and product.category_id == category.id


@pytest.mark.parametrize("policy,action", [("skip", "skip"), ("update", "update"), ("reject", "reject")])
def test_product_existing_policies_are_explicit(auth_client, import_world, admin_headers, policy, action):
    w = import_world
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row(sku="MILK-001", barcode="000000001", name="Reviewed new name", selling_price="299.50")]))
    item = mapping(auth_client, admin_headers, item, existing_policy=policy)
    assert preview(auth_client, admin_headers, item)["items"][0]["action"] == action
    confirm(auth_client, admin_headers, item, expected=422 if policy == "reject" else 200)
    w.session.expire_all()
    assert w.session.get(Product, w.milk.id).selling_price == Decimal("299.50" if policy == "update" else "280.00")
    assert w.session.get(Product, w.milk.id).name == ("Reviewed new name" if policy == "update" else "Existing milk")
    no_stock_change(w)


def test_product_update_preserves_omitted_optional_fields(auth_client, import_world, admin_headers):
    w = import_world
    headers = ["sku", "name", "category", "selling_price"]
    item = upload(auth_client, admin_headers, "products", csv_bytes(headers, [["MILK-001", "Milk revised", "Dairy", "290.00"]]))
    item = mapping(auth_client, admin_headers, item, existing_policy="update")
    confirm(auth_client, admin_headers, item)
    w.session.expire_all()
    row = w.session.get(Product, w.milk.id)
    assert row.barcode == "000000001" and row.purchase_price == Decimal("250.00")
    assert row.minimum_stock == Decimal("5.000") and row.unit == "pcs"


@pytest.mark.parametrize("rows", [
    [product_row(), product_row(name="Duplicate SKU", barcode="999000")],
    [product_row(), product_row(name="Duplicate barcode", sku="OTHER-SKU")],
    [product_row(barcode="000000001")],
])
def test_duplicate_product_identifiers_never_create_ambiguous_rows(auth_client, import_world, admin_headers, rows):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, rows))
    assert item["duplicate_rows"] + item["invalid_rows"] > 0
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "products") == 2


@pytest.mark.parametrize("rows", [
    [product_row(sku="CASE-A", barcode="BARCODE-ABC"), product_row(sku="CASE-B", barcode="barcode-abc")],
    [product_row(sku="CAFÉ", barcode="111000"), product_row(sku="CAFE", barcode="222000")],
])
def test_file_product_duplicate_preview_uses_the_mysql_identifier_collation(auth_client, import_world, admin_headers, rows):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, rows))
    assert item["invalid_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "products") == 2


def test_partial_catalog_import_is_explicit_and_reports_skipped_rejections(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row(), product_row(sku="BROKEN", barcode="999", selling_price="-1")]))
    confirm(auth_client, admin_headers, item, expected=422)
    item = mapping(auth_client, admin_headers, item, allow_partial=True)
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 1 and completed["invalid_rows"] == 1
    assert completed["skipped_rows"] == 1 and completed["partial"] is True
    assert count(import_world, "products") == 3


def test_supplier_import_preserves_phones_optional_fields_and_normalized_contact_duplicates(auth_client, import_world, admin_headers):
    content = csv_bytes(SUPPLIER_HEADERS, [supplier_row(), supplier_row(name="No contacts", phone="", email="", address="")])
    item = upload(auth_client, admin_headers, "suppliers", content)
    assert item["valid_rows"] == 2
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 2
    supplier = import_world.session.scalar(select(Supplier).where(Supplier.store_id == import_world.auth.store.id, Supplier.name == "New distributor"))
    assert supplier.phone == "03001234567" and supplier.email == "new@example.com"
    no_contacts = import_world.session.scalar(select(Supplier).where(Supplier.store_id == import_world.auth.store.id, Supplier.name == "No contacts"))
    assert no_contacts.phone is None and no_contacts.email is None
    repeat = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row(name=" new DISTRIBUTOR ", email="NEW@EXAMPLE.COM", phone="0300 1234567")]))
    assert repeat["duplicate_rows"] == repeat["skipped_rows"] == 1
    assert confirm(auth_client, admin_headers, repeat)["imported_rows"] == 0
    assert count(import_world, "suppliers") == 3
    no_stock_change(import_world)


@pytest.mark.parametrize("field,value", [("name", ""), ("email", "invalid-email"), ("phone", "123"), ("phone", "call-me"), ("name", "x" * 151)])
def test_supplier_validation_reuses_catalog_rules(auth_client, import_world, admin_headers, field, value):
    item = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row(**{field: value})]))
    assert item["invalid_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "suppliers") == 1


def test_supplier_update_is_unambiguous_and_does_not_create_purchases(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row(name="Local distributor", phone="03009999999", email="updated@example.com")]))
    item = mapping(auth_client, admin_headers, item, existing_policy="update")
    assert item["update_rows"] == 1
    confirm(auth_client, admin_headers, item)
    import_world.session.expire_all()
    assert import_world.session.get(Supplier, import_world.supplier.id).phone == "03009999999"
    assert count(import_world, "stock_receipts") == 0


def test_file_supplier_duplicate_preview_uses_mysql_name_collation(auth_client, import_world, admin_headers):
    rows = [supplier_row(name="Distributör"), supplier_row(name="Distributor")]
    item = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, rows))
    assert item["invalid_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "suppliers") == 1


def test_ambiguous_supplier_name_cannot_silently_select_a_record(auth_client, import_world, admin_headers):
    w = import_world
    w.session.add(Supplier(store_id=w.auth.store.id, name="Local distributor", email="different@example.com"))
    w.session.commit()
    item = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row(name="Local distributor")]))
    item = mapping(auth_client, admin_headers, item, existing_policy="update")
    assert item["invalid_rows"] + item["unresolved_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)


def test_two_supplier_rows_cannot_silently_update_the_same_existing_contact(auth_client, import_world, admin_headers):
    rows = [supplier_row(name="Local distributor", phone="03001111111", email="first@example.com"), supplier_row(name="Local distributor", phone="03002222222", email="second@example.com")]
    item = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, rows))
    item = mapping(auth_client, admin_headers, item, existing_policy="update")
    assert item["invalid_rows"] == 1 and item["update_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    import_world.session.expire_all()
    assert import_world.session.get(Supplier, import_world.supplier.id).phone == "03005555555"


def test_historical_sales_persist_exact_source_dates_strings_and_no_inventory_effects(auth_client, import_world, admin_headers):
    w = import_world
    content = csv_bytes(SALE_HEADERS, [sale_row(), sale_row(date="2026-01-02", invoice_number="000INV-002", quantity="3.125", unit_price="280.25", discount="20.00", on_promotion="true")])
    item = upload(auth_client, admin_headers, "sales", content, source="POS-A")
    assert item["valid_rows"] == 2 and count(w, "historical_sales") == 0
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 2
    table = model("historical_sales")
    rows = w.session.execute(select(table).where(table.c.store_id == w.auth.store.id).order_by(table.c.sale_date)).mappings().all()
    assert len(rows) == 2 and rows[0]["sale_date"] == date(2026, 1, 1)
    assert rows[0]["invoice_number"] == "000INV-001" and rows[0]["source_system"] == "POS-A"
    assert rows[0]["product_id"] == w.milk.id and rows[0]["dataset_import_id"] == item["id"]
    assert rows[1]["quantity"] == Decimal("3.125") and rows[1]["unit_price"] == Decimal("280.25")
    assert rows[1]["discount"] == Decimal("20.00") and rows[1]["promotion_active"] is True
    no_stock_change(w)


@pytest.mark.parametrize("field,value", [
    ("date", "2026-02-30"), ("date", "01/02/2026"), ("date", "2026-01-01T10:00:00Z"),
    ("date", ""), ("date", "0001-01-01"), ("invoice_number", ""), ("line_number", "0"), ("line_number", "1.5"),
    ("quantity", "0"), ("quantity", "-1"), ("quantity", "1.0001"),
    ("quantity", "NaN"), ("quantity", "1e3"), ("unit_price", "-1"),
    ("unit_price", "1.001"), ("discount", "-0.01"), ("discount", "561.00"),
    ("on_promotion", "maybe"),
])
def test_invalid_historical_values_block_atomic_confirmation(auth_client, import_world, admin_headers, field, value):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(**{field: value})]))
    assert item["invalid_rows"] == 1
    assert preview(auth_client, admin_headers, item)["items"][0]["errors"]
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "historical_sales") == 0
    no_stock_change(import_world)


def test_explicit_dmy_mapping_preserves_store_local_day(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(date="01/02/2026")]))
    item = mapping(auth_client, admin_headers, item, date_format="DMY")
    assert item["valid_rows"] == 1
    confirm(auth_client, admin_headers, item)
    table = model("historical_sales")
    assert import_world.session.scalar(select(table.c.sale_date).where(table.c.dataset_import_id == item["id"])) == date(2026, 2, 1)


@pytest.mark.parametrize("identifiers", [{"sku": "UNKNOWN", "barcode": ""}, {"sku": "", "barcode": "999999999"}, {"sku": "UNKNOWN", "barcode": "999999999"}])
def test_unknown_identifiers_require_explicit_current_store_product_mapping(auth_client, import_world, admin_headers, identifiers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(**identifiers)]))
    assert item["unresolved_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    foreign = mapping(auth_client, admin_headers, item, product_mappings={"2": import_world.foreign_product.id})
    assert foreign["invalid_rows"] == 1
    confirm(auth_client, admin_headers, foreign, expected=422)
    item = mapping(auth_client, admin_headers, item, product_mappings={"2": import_world.milk.id})
    assert item["valid_rows"] == 1
    confirm(auth_client, admin_headers, item)
    assert count(import_world, "historical_sales") == 1


def test_sku_barcode_disagreement_is_rejected_even_with_mapping(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(barcode="000000002")]))
    assert item["invalid_rows"] == 1
    item = mapping(auth_client, admin_headers, item, product_mappings={"2": import_world.milk.id})
    assert item["invalid_rows"] == 1
    confirm(auth_client, admin_headers, item, expected=422)
    # Explicitly stop using one conflicting source column; do not guess a match.
    columns = {name: name for name in SALE_HEADERS if name != "barcode"}
    item = mapping(auth_client, admin_headers, item, columns=columns)
    assert item["valid_rows"] == 1
    confirm(auth_client, admin_headers, item)


@pytest.mark.parametrize("reference", ["foreign_product", "bread", "milk"])
def test_explicit_product_resolution_must_match_known_identifiers_and_current_store(auth_client, import_world, admin_headers, reference):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    mapped = getattr(import_world, reference)
    item = mapping(auth_client, admin_headers, item, product_mappings={"2": mapped.id})
    if reference == "milk":
        assert item["valid_rows"] == 1 and item["invalid_rows"] == 0
        confirm(auth_client, admin_headers, item)
        assert count(import_world, "historical_sales") == 1
    else:
        assert item["invalid_rows"] == 1 and item["create_rows"] == 0
        confirm(auth_client, admin_headers, item, expected=422)
        assert count(import_world, "historical_sales") == 0
    no_stock_change(import_world)


def test_sales_require_all_blocking_rows_resolved_and_explicit_rejections_visible(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(), sale_row(line_number="2", sku="UNKNOWN", barcode="")]))
    confirm(auth_client, admin_headers, item, expected=422)
    item = mapping(auth_client, admin_headers, item, allow_partial=True, expected=422)
    current = auth_client.get("/api/imports", headers=admin_headers).json()["items"][0]
    current = mapping(auth_client, admin_headers, current, rejected_rows=[3])
    completed = confirm(auth_client, admin_headers, current)
    assert completed["imported_rows"] == 1 and completed["skipped_rows"] == 1
    assert count(import_world, "historical_sales") == 1


def test_same_file_warning_and_overlapping_sales_are_deduplicated_by_source_key(auth_client, import_world, admin_headers):
    content = csv_bytes(SALE_HEADERS, [sale_row()])
    first = upload(auth_client, admin_headers, "sales", content)
    confirm(auth_client, admin_headers, first)
    repeat = upload(auth_client, admin_headers, "sales", content)
    assert repeat["duplicate_of"] == first["id"]
    assert repeat["duplicate_rows"] == repeat["skipped_rows"] == 1
    assert confirm(auth_client, admin_headers, repeat)["imported_rows"] == 0
    overlap = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(), sale_row(line_number="2", sku="BREAD-001", barcode="000000002", unit_price="150.00")]))
    assert overlap["valid_rows"] == 2 and overlap["duplicate_rows"] == 1 and overlap["create_rows"] == 1
    completed = confirm(auth_client, admin_headers, overlap)
    assert completed["imported_rows"] == 1 and completed["skipped_rows"] == 1
    assert count(import_world, "historical_sales") == 2


def test_same_transaction_key_with_different_values_is_a_visible_conflict(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    confirm(auth_client, admin_headers, item)
    conflict = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(quantity="3")]))
    assert conflict["invalid_rows"] == 1
    assert "conflict" in str(preview(auth_client, admin_headers, conflict)["items"][0]["errors"]).lower()
    confirm(auth_client, admin_headers, conflict, expected=409)
    assert count(import_world, "historical_sales") == 1


def test_duplicate_invoice_lines_inside_file_are_not_double_counted(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(), sale_row()]))
    assert item["duplicate_rows"] == 1
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 1 and completed["skipped_rows"] == 1
    assert count(import_world, "historical_sales") == 1


def test_duplicate_key_different_values_inside_file_blocks_all_sales(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(), sale_row(quantity="3")]))
    assert item["invalid_rows"] > 0
    confirm(auth_client, admin_headers, item, expected=409)
    assert count(import_world, "historical_sales") == 0


def test_transaction_keys_are_scoped_to_store_and_case_sensitive_source(auth_client, import_world, admin_headers):
    content = csv_bytes(SALE_HEADERS, [sale_row()])
    for source in ("POS-A", "pos-a"):
        confirm(auth_client, admin_headers, upload(auth_client, admin_headers, "sales", content, source=source))
    outsider_token = issue_access_token(import_world.auth.outsider.id, import_world.auth.other_store.id)
    other = {"Authorization": f"Bearer {outsider_token.token}"}
    confirm(auth_client, other, upload(auth_client, other, "sales", content, source="POS-A"))
    assert count(import_world, "historical_sales") == 2


def test_invoice_preserves_case_and_line_numbers_are_canonical_positive_integers(auth_client, import_world, admin_headers):
    rows = [sale_row(invoice_number="INV-A", line_number="01"), sale_row(invoice_number="inv-a", line_number="01"), sale_row(invoice_number="INV-A", line_number="1")]
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, rows))
    assert item["valid_rows"] == 3 and item["duplicate_rows"] == 1 and item["create_rows"] == 2
    confirm(auth_client, admin_headers, item)
    table = model("historical_sales")
    values = import_world.session.execute(select(table.c.invoice_number, table.c.line_number).where(table.c.store_id == import_world.auth.store.id)).all()
    assert set(values) == {("INV-A", "1"), ("inv-a", "1")}


def test_explicit_column_mapping_and_store_private_mapping_template(auth_client, import_world, admin_headers):
    headers = ["Product Code", "Product Name", "Department", "Sale Price"]
    item = upload(auth_client, admin_headers, "products", csv_bytes(headers, [["MAPPED-1", "Mapped milk", "Dairy", "280.00"]]))
    confirm(auth_client, admin_headers, item, expected=422)
    columns = {"sku": "Product Code", "name": "Product Name", "category": "Department", "selling_price": "Sale Price"}
    item = mapping(auth_client, admin_headers, item, columns=columns, template_name="My catalog export")
    assert item["valid_rows"] == 1
    assert count(import_world, "import_column_mappings") == 1
    confirm(auth_client, admin_headers, item)
    assert count(import_world, "products") == 3
    templates = auth_client.get("/api/imports/mapping-templates", headers=admin_headers).json()
    assert templates["total"] == 1 and templates["items"][0]["name"] == "My catalog export"
    other_token = issue_access_token(import_world.auth.outsider.id, import_world.auth.other_store.id)
    other_templates = auth_client.get("/api/imports/mapping-templates", headers={"Authorization": f"Bearer {other_token.token}"}).json()
    assert other_templates["total"] == 0 and other_templates["items"] == []


@pytest.mark.parametrize("changes", [
    {"columns": {"store_id": "sku"}},
    {"columns": {"current_stock": "sku"}},
    {"columns": {"sku": "not-a-header"}},
    {"columns": {"sku": "sku", "name": "sku"}},
    {"existing_policy": "overwrite-everything"},
    {"date_format": "guess"},
    {"product_mappings": {"999999": 1}},
    {"rejected_rows": [1]},
    {"store_id": 999999},
])
def test_invalid_mapping_rejected(auth_client, import_world, admin_headers, changes):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row()]))
    mapping(auth_client, admin_headers, item, expected=422, **changes)
    assert count(import_world, "products") == 2


def test_revision_prevents_confirming_outdated_preview_and_completed_confirmation_replays(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row()]))
    revised = mapping(auth_client, admin_headers, item, existing_policy="reject")
    assert revised["revision"] > item["revision"]
    confirm(auth_client, admin_headers, item, expected=409)
    completed = confirm(auth_client, admin_headers, revised)
    replay = confirm(auth_client, admin_headers, revised)
    assert replay == completed
    assert count(import_world, "products") == 3
    mapping(auth_client, admin_headers, revised, existing_policy="update", expected=409)


def test_cancelled_import_cannot_be_confirmed_or_remapped(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    response = auth_client.post(f"/api/imports/{item['id']}/cancel", headers=admin_headers)
    assert response.status_code == 200 and response.json()["status"] == "CANCELLED"
    assert detail(auth_client, admin_headers, item)["status"] == "CANCELLED"
    confirm(auth_client, admin_headers, item, expected=409)
    mapping(auth_client, admin_headers, item, expected=409)
    assert count(import_world, "historical_sales") == 0


def test_confirmation_revalidates_changed_catalog_before_writing(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row()]))
    assert item["valid_rows"] == 1
    import_world.category.is_active = False
    import_world.session.commit()
    confirm(auth_client, admin_headers, item, expected=409)
    assert count(import_world, "products") == 2


def test_actual_mysql_failure_is_atomic_visible_and_retry_recovers(auth_client, import_world, admin_headers):
    w = import_world
    item = upload(auth_client, admin_headers, "products", csv_bytes(PRODUCT_HEADERS, [product_row(), product_row(sku="SECOND", barcode="000000999", name="Failure candidate")]))
    triggered = []

    def fail_second_row(session, flush_context, instances):
        for row in session.new:
            if isinstance(row, Product) and row.name == "Failure candidate":
                row.purchase_price = Decimal("-1.00")
                triggered.append(True)

    event.listen(w.session, "before_flush", fail_second_row)
    try:
        response = auth_client.post(f"/api/imports/{item['id']}/confirm", headers=admin_headers, json={"revision": item["revision"]})
    finally:
        event.remove(w.session, "before_flush", fail_second_row)
    assert triggered and response.status_code == 503, response.text
    assert "traceback" not in response.text.lower() and "insert into" not in response.text.lower()
    assert count(w, "products") == 2
    failed = detail(auth_client, admin_headers, item)
    assert failed["status"] == "FAILED" and failed["imported_rows"] == 0 and failed["error_summary"]
    completed = confirm(auth_client, admin_headers, failed)
    assert completed["status"] == "COMPLETED" and completed["imported_rows"] == 2
    assert count(w, "products") == 4
    no_stock_change(w)


def workbook_bytes(headers, rows, *, extra_sheet=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    if extra_sheet:
        workbook.create_sheet("Ambiguous data")
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_xlsx_reads_string_identifiers_without_losing_leading_zeroes(auth_client, import_world, admin_headers):
    content = workbook_bytes(PRODUCT_HEADERS, [product_row()])
    item = upload(auth_client, admin_headers, "products", content, filename="products.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert item["valid_rows"] == 1
    confirm(auth_client, admin_headers, item)
    stored = import_world.session.scalar(select(Product).where(Product.store_id == import_world.auth.store.id, Product.sku == "NEW-MILK"))
    assert stored.barcode == "000896400000001"


def rewrite_worksheet(content, transform):
    buffer = BytesIO()
    with ZipFile(BytesIO(content)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as destination:
        for entry in source.infolist():
            value = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                value = transform(value)
            destination.writestr(entry.filename, value)
    return buffer.getvalue()


def malformed_worksheet(xml, problem):
    dimension = re.search(rb'<dimension ref="A1:B3"\s*/>', xml)
    assert dimension is not None
    xml = xml.replace(dimension.group(0), b'<dimension ref="A1:B3"/>')
    if problem == "underreported_rows":
        return xml.replace(b'<dimension ref="A1:B3"/>', b'<dimension ref="A1:B2"/>')
    if problem == "underreported_columns":
        return xml.replace(b'<dimension ref="A1:B3"/>', b'<dimension ref="A1:A3"/>')
    if problem == "far_row":
        return xml.replace(b'<row r="3">', b'<row r="1000000">').replace(b'r="A3"', b'r="A1000000"').replace(b'r="B3"', b'r="B1000000"')
    if problem == "far_column":
        return xml.replace(b'r="B3"', b'r="XFD3"')
    if problem == "cell_row_mismatch":
        return xml.replace(b'r="A3"', b'r="A4"')
    if problem in {"duplicate_cell", "unordered_cells"}:
        first = re.search(rb'<c r="A3"[^>]*>.*?</c>', xml).group(0)
        second = re.search(rb'<c r="B3"[^>]*>.*?</c>', xml).group(0)
        return xml.replace(first, first + first) if problem == "duplicate_cell" else xml.replace(first + second, second + first)
    if problem in {"duplicate_row", "unordered_rows"}:
        first = re.search(rb'<row r="2"[^>]*>.*?</row>', xml).group(0)
        second = re.search(rb'<row r="3"[^>]*>.*?</row>', xml).group(0)
        return xml.replace(second, second + second) if problem == "duplicate_row" else xml.replace(first + second, second + first)
    raise AssertionError(f"Unknown worksheet fixture: {problem}")


@pytest.mark.parametrize("problem", ["underreported_rows", "underreported_columns", "far_row", "far_column", "cell_row_mismatch", "duplicate_cell", "unordered_cells", "duplicate_row", "unordered_rows"])
def test_xlsx_physical_coordinates_cannot_silently_truncate_or_pad_uploaded_data(auth_client, import_world, admin_headers, problem):
    ordinary = workbook_bytes(["name", "phone"], [["First spreadsheet supplier", "03001111111"], ["Second spreadsheet supplier", "03002222222"]])
    malicious = rewrite_worksheet(ordinary, lambda xml: malformed_worksheet(xml, problem))
    assert malicious != ordinary
    upload(auth_client, admin_headers, "suppliers", malicious, filename="coordinates.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert count(import_world, "dataset_imports") == 0
    assert count(import_world, "suppliers") == 1


def test_xlsx_missing_declared_dimension_uses_all_bounded_physical_rows(auth_client, import_world, admin_headers):
    ordinary = workbook_bytes(["name", "phone"], [["First spreadsheet supplier", "03001111111"], ["Second spreadsheet supplier", "03002222222"]])

    def omit_dimension(xml):
        dimension = re.search(rb'<dimension ref="A1:B3"\s*/>', xml)
        assert dimension is not None
        return xml.replace(dimension.group(0), b"")

    no_dimension = rewrite_worksheet(ordinary, omit_dimension)
    item = upload(auth_client, admin_headers, "suppliers", no_dimension, filename="no-dimension.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert item["total_rows"] == item["valid_rows"] == item["create_rows"] == 2
    assert len(preview(auth_client, admin_headers, item)["items"]) == 2
    assert count(import_world, "suppliers") == 1
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 2
    assert count(import_world, "suppliers") == 3
    no_stock_change(import_world)


def test_xlsx_bounds_must_belong_to_the_selected_relationship_part(auth_client, import_world, admin_headers):
    """An unreferenced small worksheet cannot hide selected trailing records."""
    ordinary = workbook_bytes(["name", "phone"], [["First spreadsheet supplier", "03001111111"], ["Second spreadsheet supplier", "03002222222"]])
    buffer = BytesIO()
    with ZipFile(BytesIO(ordinary)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as destination:
        actual_sheet = source.read("xl/worksheets/sheet1.xml")
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                destination.writestr("xl/custom/data.xml", content)
            else:
                if entry.filename in {"xl/_rels/workbook.xml.rels", "[Content_Types].xml"}:
                    assert b"/xl/worksheets/sheet1.xml" in content
                    content = content.replace(b"/xl/worksheets/sheet1.xml", b"/xl/custom/data.xml")
                destination.writestr(entry.filename, content)
        dummy = re.sub(rb'<row r="3"[^>]*>.*?</row>', b"", actual_sheet).replace(b"A1:B3", b"A1:B2")
        destination.writestr("xl/worksheets/dummy.xml", dummy)
    upload(auth_client, admin_headers, "suppliers", buffer.getvalue(), filename="redirected-sheet.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert count(import_world, "dataset_imports") == 0
    assert count(import_world, "suppliers") == 1


@pytest.mark.parametrize("encoding,bom", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_xlsx_utf16_entity_declarations_are_rejected_before_xml_parsing(auth_client, import_world, admin_headers, encoding, bom):
    ordinary = workbook_bytes(["name", "phone"], [["UTF16 supplier", "03001111111"]])

    def inject_encoded_entity(xml):
        source = xml.decode("utf-8")
        assert "UTF16 supplier" in source
        source = source.replace("UTF16 supplier", "&supplier;")
        declaration = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE worksheet [<!ENTITY supplier "Unexpected expansion">]>'
        return bom + (declaration + source).encode(encoding)

    malicious = rewrite_worksheet(ordinary, inject_encoded_entity)
    response = upload(auth_client, admin_headers, "suppliers", malicious, filename="utf16-entities.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert "entity declarations" in response["detail"].lower()
    assert count(import_world, "dataset_imports") == 0
    assert count(import_world, "suppliers") == 1
    no_stock_change(import_world)


@pytest.mark.parametrize("encoding,bom", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_xlsx_ordinary_utf16_worksheet_preserves_all_previewed_rows(auth_client, import_world, admin_headers, encoding, bom):
    ordinary = workbook_bytes(["name", "phone"], [["UTF16 first supplier", "03001111111"], ["UTF16 second supplier", "03002222222"]])

    def encode_xml(xml):
        declaration = '<?xml version="1.0" encoding="UTF-16"?>'
        return bom + (declaration + xml.decode("utf-8")).encode(encoding)

    content = rewrite_worksheet(ordinary, encode_xml)
    item = upload(auth_client, admin_headers, "suppliers", content, filename="utf16-ordinary.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert item["total_rows"] == item["valid_rows"] == item["create_rows"] == 2
    rows = preview(auth_client, admin_headers, item)["items"]
    assert [row["original"]["phone"] for row in rows] == ["03001111111", "03002222222"]
    assert count(import_world, "suppliers") == 1
    completed = confirm(auth_client, admin_headers, item)
    assert completed["imported_rows"] == 2
    assert count(import_world, "suppliers") == 3
    no_stock_change(import_world)


@pytest.mark.parametrize("kind,headers,rows,extra_sheet", [
    ("products", PRODUCT_HEADERS, [product_row(name="=1+1")], False),
    ("suppliers", SUPPLIER_HEADERS, [supplier_row()], True),
])
def test_unsafe_or_ambiguous_spreadsheets_are_rejected(auth_client, import_world, admin_headers, kind, headers, rows, extra_sheet):
    upload(auth_client, admin_headers, kind, workbook_bytes(headers, rows, extra_sheet=extra_sheet), filename="records.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert count(import_world, "historical_sales") == 0


@pytest.mark.parametrize("kind,headers,rows", [
    ("products", PRODUCT_HEADERS, [product_row(barcode=123456)]),
    ("products", PRODUCT_HEADERS, [product_row(sku=123456)]),
    ("suppliers", SUPPLIER_HEADERS, [supplier_row(phone=3001234567)]),
    ("sales", SALE_HEADERS, [sale_row(invoice_number=123)]),
])
def test_xlsx_numeric_identifiers_are_invalid_instead_of_inventing_missing_zeroes(auth_client, import_world, admin_headers, kind, headers, rows):
    item = upload(auth_client, admin_headers, kind, workbook_bytes(headers, rows), filename="records.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert item["invalid_rows"] == 1
    row = preview(auth_client, admin_headers, item)["items"][0]
    assert row["errors"] and row["action"] == "reject"
    confirm(auth_client, admin_headers, item, expected=422)
    assert count(import_world, "historical_sales") == 0


def test_xlsx_zip_expansion_is_bounded_before_workbook_parse(auth_client, import_world, admin_headers):
    ordinary = workbook_bytes(SUPPLIER_HEADERS, [supplier_row()])
    buffer = BytesIO()
    with ZipFile(BytesIO(ordinary)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as destination:
        for entry in source.infolist():
            destination.writestr(entry.filename, source.read(entry.filename))
        destination.writestr("xl/worksheets/excessively-compressed.xml", b"x" * 2_000_000)
    response = upload(auth_client, admin_headers, "suppliers", buffer.getvalue(), filename="bomb.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert "compress" in response["detail"].lower()


@pytest.mark.parametrize("number", [b"1e999", b"-1e999", b"NaN"])
def test_xlsx_nonfinite_numeric_xml_is_rejected_before_json_staging(auth_client, import_world, admin_headers, number):
    ordinary = workbook_bytes(PRODUCT_HEADERS, [product_row(selling_price=280.25)])
    buffer = BytesIO()
    with ZipFile(BytesIO(ordinary)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as destination:
        for entry in source.infolist():
            content = source.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                assert b"<v>280.25</v>" in content
                content = content.replace(b"<v>280.25</v>", b"<v>" + number + b"</v>")
            destination.writestr(entry.filename, content)
    upload(auth_client, admin_headers, "products", buffer.getvalue(), filename="nonfinite.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)
    assert count(import_world, "dataset_imports") == 0


@pytest.mark.parametrize("member,payload", [("../outside.txt", b"unsafe"), ("xl/vbaProject.bin", b"macro"), ("xl/externalLinks/externalLink1.xml", b"link"), ("xl/embeddings/embedded.bin", b"embedded"), ("unsafe.xml", b'<!DOCTYPE data [<!ENTITY example "unsafe">]><data/>' )])
def test_xlsx_rejects_archive_traversal_macros_external_links_embeddings_and_entities(auth_client, import_world, admin_headers, member, payload):
    ordinary = workbook_bytes(SUPPLIER_HEADERS, [supplier_row()])
    buffer = BytesIO()
    with ZipFile(BytesIO(ordinary)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as destination:
        for entry in source.infolist():
            destination.writestr(entry.filename, source.read(entry.filename))
        destination.writestr(member, payload)
    upload(auth_client, admin_headers, "suppliers", buffer.getvalue(), filename="unsafe.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", expected=422)


def test_upload_size_and_row_limits_are_enforced(auth_client, import_world, admin_headers, monkeypatch):
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "import_max_bytes", 40)
    upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row()]), expected=413)
    monkeypatch.setattr(settings, "import_max_bytes", 50 * 1024 * 1024)
    monkeypatch.setattr(settings, "import_max_rows", 1)
    upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row(), supplier_row(name="Other")]), expected=422)


@pytest.mark.parametrize("declared", [None, b"1", b"not-a-number", b"-1", b"999999999"])
def test_pre_multipart_guard_bounds_actual_stream_without_trusting_content_length(monkeypatch, declared):
    from app.core.config import get_settings
    from app.core.import_body_limit import ImportBodyLimitMiddleware

    monkeypatch.setattr(get_settings(), "import_max_bytes", 1)
    messages = []
    downstream_calls = []
    receive_calls = []

    async def downstream(scope, receive, send):
        downstream_calls.append(True)

    async def receive():
        receive_calls.append(True)
        return {"type": "http.request", "body": b"x" * (128 * 1024), "more_body": True}

    async def send(message):
        messages.append(message)

    scope = {"type": "http", "path": "/api/imports/upload", "method": "POST", "headers": [] if declared is None else [(b"content-length", declared)]}
    asyncio.run(ImportBodyLimitMiddleware(downstream)(scope, receive, send))
    assert not downstream_calls  # Multipart parser must never see an unbounded stream.
    assert messages[0]["type"] == "http.response.start" and messages[0]["status"] == 413
    assert len(receive_calls) <= 9


def test_pre_multipart_guard_replays_bounded_input_exactly(monkeypatch):
    from app.core.config import get_settings
    from app.core.import_body_limit import ImportBodyLimitMiddleware

    monkeypatch.setattr(get_settings(), "import_max_bytes", 1024)
    chunks = iter([b"multipart-first", b"-second", b"-last"])
    collected = []
    sent = []

    async def receive():
        chunk = next(chunks)
        return {"type": "http.request", "body": chunk, "more_body": chunk != b"-last"}

    async def downstream(scope, replay, send):
        while True:
            message = await replay()
            collected.append(message["body"])
            if not message["more_body"]:
                break
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "path": "/api/imports/upload", "method": "POST", "headers": []}
    asyncio.run(ImportBodyLimitMiddleware(downstream)(scope, receive, send))
    assert b"".join(collected) == b"multipart-first-second-last"
    assert sent[0]["status"] == 204


def test_history_preview_filters_errors_and_pagination_are_store_scoped(auth_client, import_world, admin_headers):
    content = csv_bytes(PRODUCT_HEADERS, [product_row(), product_row(sku="BAD", name=""), product_row(sku="UNKNOWN", barcode="777", category="Not mapped")])
    first = upload(auth_client, admin_headers, "products", content)
    second = upload(auth_client, admin_headers, "suppliers", csv_bytes(SUPPLIER_HEADERS, [supplier_row()]))
    response = auth_client.get("/api/imports", headers=admin_headers, params={"page_size": 1})
    assert response.status_code == 200
    assert response.json()["total"] == 2 and response.json()["total_pages"] == 2
    assert response.json()["items"][0]["id"] == second["id"]
    for kind, total in (("all", 3), ("valid", 1), ("invalid", 1), ("unresolved", 1), ("duplicates", 0)):
        rows = preview(auth_client, admin_headers, first, filter=kind, page_size=1)
        assert rows["total"] == total and len(rows["items"]) <= 1
    errors = auth_client.get(f"/api/imports/{first['id']}/errors", headers=admin_headers, params={"page_size": 1})
    assert errors.status_code == 200 and errors.json()["total"] >= 2 and len(errors.json()["items"]) == 1


@pytest.mark.parametrize("endpoint", ["", "/preview", "/errors", "/status"])
def test_foreign_import_reads_are_indistinguishable_from_missing(auth_client, import_world, admin_headers, endpoint):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    token = issue_access_token(import_world.auth.outsider.id, import_world.auth.other_store.id)
    response = auth_client.get(f"/api/imports/{item['id']}{endpoint}", headers={"Authorization": f"Bearer {token.token}"})
    assert response.status_code == 404
    assert "server" not in response.text.lower() and "path" not in response.text.lower()


@pytest.mark.parametrize("endpoint,payload", [("/mapping", {"columns": {}}), ("/confirm", {"revision": 1}), ("/cancel", None)])
def test_foreign_import_mutations_cannot_target_another_store(auth_client, import_world, admin_headers, endpoint, payload):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    token = issue_access_token(import_world.auth.outsider.id, import_world.auth.other_store.id)
    response = auth_client.post(f"/api/imports/{item['id']}{endpoint}", headers={"Authorization": f"Bearer {token.token}"}, json=payload)
    assert response.status_code == 404
    assert detail(auth_client, admin_headers, item)["status"] == "READY"


def test_cashier_cannot_upload_confirm_map_cancel_or_read_private_imports(auth_client, import_world, admin_headers, cashier_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    upload(auth_client, cashier_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]), expected=403)
    for endpoint, payload in (("mapping", {"columns": {}}), ("confirm", {"revision": item["revision"]}), ("cancel", None)):
        assert auth_client.post(f"/api/imports/{item['id']}/{endpoint}", headers=cashier_headers, json=payload).status_code == 403
    for path in ("/api/imports", f"/api/imports/{item['id']}", f"/api/imports/{item['id']}/preview", "/api/historical-sales/summary"):
        assert auth_client.get(path, headers=cashier_headers).status_code == 403


def test_role_and_membership_rechecked_at_confirmation(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    import_world.auth.admin_membership.role = Role.CASHIER
    import_world.session.commit()
    confirm(auth_client, admin_headers, item, expected=403)
    import_world.auth.admin_membership.is_active = False
    import_world.session.commit()
    assert auth_client.get("/api/imports", headers=admin_headers).status_code == 401


@pytest.mark.parametrize("path", ["/api/imports", "/api/imports/1", "/api/imports/1/preview", "/api/imports/templates/products", "/api/historical-sales/summary"])
def test_import_reads_require_authentication(auth_client, path):
    assert auth_client.get(path).status_code == 401


@pytest.mark.parametrize("kind,required", [("products", {"sku", "name", "category", "selling_price"}), ("suppliers", {"name"}), ("sales", {"date", "invoice_number", "line_number", "quantity", "unit_price"})])
def test_downloadable_templates_are_parseable_demonstration_csvs(auth_client, import_world, admin_headers, kind, required):
    response = auth_client.get(f"/api/imports/templates/{kind}", headers=admin_headers)
    assert response.status_code == 200 and "text/csv" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    reader = csv.DictReader(StringIO(response.content.decode("utf-8-sig")))
    assert required <= set(reader.fieldnames)
    assert len(list(reader)) > 0


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 101}, {"page": 1000001}])
def test_import_history_pagination_limits(auth_client, import_world, admin_headers, params):
    assert auth_client.get("/api/imports", headers=admin_headers, params=params).status_code == 422


def test_historical_aggregation_uses_only_observed_dates_real_values_and_current_store(auth_client, import_world, admin_headers):
    rows = [sale_row(quantity="2", discount="10"), sale_row(date="2026-01-03", invoice_number="000INV-002", quantity="3", unit_price="100.25", on_promotion="true")]
    confirm(auth_client, admin_headers, upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, rows)))
    response = auth_client.get("/api/historical-sales/summary", headers=admin_headers, params={"from_date": "2026-01-01", "to_date": "2026-01-05"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["records"] == 2 and body["units_sold"] == "5.000" and body["total_sales"] == "850.75"
    assert [day["date"] for day in body["daily"]] == ["2026-01-01", "2026-01-03"]
    assert body["daily"][0]["units_sold"] == "2.000" and body["daily"][0]["total_sales"] == "550.00"
    token = issue_access_token(import_world.auth.outsider.id, import_world.auth.other_store.id)
    other = auth_client.get("/api/historical-sales/summary", headers={"Authorization": f"Bearer {token.token}"}, params={"from_date": "2026-01-01", "to_date": "2026-01-05"}).json()
    assert other["records"] == 0 and other["daily"] == []
    foreign = auth_client.get("/api/historical-sales/summary", headers=admin_headers, params={"product_id": import_world.foreign_product.id})
    assert foreign.status_code == 404
    no_stock_change(import_world)


@pytest.mark.parametrize("params", [{"to_date": "0001-01-01"}, {"from_date": "2026-01-02", "to_date": "2026-01-01"}, {"from_date": "2025-01-01", "to_date": "2026-01-02"}])
def test_historical_aggregation_date_bounds_never_cause_unhandled_errors(auth_client, import_world, admin_headers, params):
    response = auth_client.get("/api/historical-sales/summary", headers=admin_headers, params=params)
    assert response.status_code in {200, 422}, response.text
    if response.status_code == 200:
        assert response.json()["records"] == 0 and response.json()["daily"] == []


def test_dashboard_additive_import_metrics_preserve_catalog_inventory_values(auth_client, import_world, admin_headers):
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    confirm(auth_client, admin_headers, item)
    response = auth_client.get("/api/dashboard/summary", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["active_products"] == 2 and body["active_categories"] == 1 and body["active_suppliers"] == 1
    summary = auth_client.get("/api/imports/summary", headers=admin_headers)
    assert summary.status_code == 200
    body = summary.json()
    assert body["total_completed_imports"] == 1 and body["historical_sales_records"] == 1 and body["last_import_at"]


def test_import_metadata_uses_exact_decimals_and_scoped_unique_source_keys():
    table = model("historical_sales")
    assert table.c.quantity.type.precision == 14 and table.c.quantity.type.scale == 3
    assert table.c.unit_price.type.precision == table.c.discount.type.precision == 12
    assert table.c.unit_price.type.scale == table.c.discount.type.scale == 2
    assert table.c.invoice_number.type.collation == table.c.source_system.type.collation == table.c.line_number.type.collation == "utf8mb4_bin"
    constraints = {item.name: item for item in table.constraints}
    assert [column.name for column in constraints["uq_sales_source_line"].columns] == ["store_id", "source_system", "invoice_number", "line_number"]


@pytest.mark.parametrize("target", ["product", "import", "error", "row"])
def test_mysql_rejects_cross_store_import_relationships(auth_client, import_world, admin_headers, target):
    w = import_world
    item = upload(auth_client, admin_headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    if target in {"product", "import"}:
        table = model("historical_sales")
        values = {"store_id": w.auth.store.id if target == "product" else w.auth.other_store.id, "product_id": w.foreign_product.id, "sale_date": date(2026, 1, 1), "invoice_number": "SCHEMA-FOREIGN", "line_number": "1", "quantity": Decimal("1.000"), "unit_price": Decimal("1.00"), "discount": Decimal("0.00"), "promotion_active": False, "source_system": "schema-test", "source_kind": "IMPORTED_HISTORY", "dataset_import_id": item["id"], "source_row_number": 2, "value_hash": "0" * 64}
    elif target == "error":
        table = model("dataset_import_errors")
        values = {"store_id": w.auth.other_store.id, "dataset_import_id": item["id"], "row_number": 2, "field": "sku", "code": "test", "message": "Test foreign import"}
    else:
        table = model("dataset_import_rows")
        values = {"store_id": w.auth.other_store.id, "dataset_import_id": item["id"], "row_number": 3, "original": {}, "normalized": {}, "status": "invalid", "action": "reject", "errors": []}
    with pytest.raises((IntegrityError, OperationalError)) as caught, w.session.begin_nested():
        w.session.execute(table.insert().values(**values))
    assert caught.value.orig.args[0] == 1452
    assert count(w, "historical_sales") == 0


@pytest.fixture
def concurrent_import_world(auth_settings):
    engine = get_database_engine()
    suffix = uuid4().hex
    code = f"IMPORT-CONCURRENT-{suffix}"
    email = f"import-concurrent-{suffix}@example.test"
    owned_ids = {}
    app = None
    try:
        # Install cleanup before the first write: COMMIT can be durable even
        # when its acknowledgement is lost and this fixture never yields.
        with Session(engine, expire_on_commit=False) as session:
            store = Store(code=code, name="Isolated import concurrency verification")
            user = User(full_name="Import concurrency verifier", email=email, password_hash="not-a-login-credential")
            session.add_all([store, user])
            session.flush()
            store_id, user_id = store.id, user.id
            owned_ids.update(stores=store_id, users=user_id)
            membership = StoreMembership(store_id=store_id, user_id=user_id, role=Role.ADMIN)
            category = Category(store_id=store_id, name="Dairy")
            session.add_all([membership, category])
            session.flush()
            owned_ids.update(store_memberships=membership.id, categories=category.id)
            milk = Product(store_id=store_id, category_id=category.id, name="Concurrency milk", sku="MILK-001", barcode="000000001", purchase_price=Decimal("250.00"), selling_price=Decimal("280.00"))
            session.add(milk)
            session.flush()
            owned_ids["products"] = milk.id
            session.commit()
            token = issue_access_token(user_id, store_id)
        app = create_app()

        def independent_session():
            with Session(engine, expire_on_commit=False) as session:
                try:
                    yield session
                except Exception:
                    session.rollback()
                    raise

        app.dependency_overrides[get_database_session] = independent_session
        w = SimpleNamespace(app=app, store_id=store_id, user_id=user_id, headers={"Authorization": f"Bearer {token.token}"})
        yield w
    finally:
        if app is not None:
            app.dependency_overrides.clear()
        # Never retry an uncertain COMMIT. A separate checkout determines
        # whether these exact captured UUID-owned records actually persisted.
        _cleanup_concurrent_import_fixture(engine, code, email, owned_ids)


def _cleanup_concurrent_import_fixture(engine, code, email, owned_ids):
    with engine.begin() as connection:
        store_id = connection.scalar(select(Store.id).where(Store.code == code))
        user_id = connection.scalar(select(User.id).where(User.email == email))
        if store_id is None and user_id is None:
            return
        assert store_id is not None and store_id == owned_ids.get("stores")
        assert user_id is not None and user_id == owned_ids.get("users")
        assert connection.scalar(select(Store.code).where(Store.id == store_id)) == code
        assert connection.scalar(select(User.email).where(User.id == user_id)) == email
        memberships = connection.scalars(select(StoreMembership.store_id).where(StoreMembership.user_id == user_id)).all()
        assert memberships == [store_id]
        assert connection.scalar(select(StoreMembership.id).where(StoreMembership.user_id == user_id, StoreMembership.store_id == store_id)) == owned_ids.get("store_memberships")
        assert connection.scalar(select(Category.store_id).where(Category.id == owned_ids.get("categories"))) == store_id
        assert connection.scalar(select(Product.store_id).where(Product.id == owned_ids.get("products"))) == store_id
        assert connection.scalar(select(func.count()).select_from(model("inventory_batches")).where(model("inventory_batches").c.store_id == store_id)) == 0
        assert connection.scalar(select(func.count()).select_from(model("stock_movements")).where(model("stock_movements").c.store_id == store_id)) == 0
        cleanup_ids = []
        for table in reversed(Base.metadata.sorted_tables):
            if table.name not in {"stores", "users"} and "store_id" in table.c:
                fixture_ids = connection.scalars(select(table.c.id).where(table.c.store_id == store_id).order_by(table.c.id.desc())).all()
                cleanup_ids.append((table, fixture_ids))
        for table, fixture_ids in cleanup_ids:
            for fixture_id in fixture_ids:
                connection.execute(delete(table).where(table.c.store_id == store_id, table.c.id == fixture_id))
        connection.execute(delete(Store).where(Store.id == store_id, Store.code == code))
        connection.execute(delete(User).where(User.id == user_id, User.email == email))


@pytest.mark.parametrize("commit_durable", [False, True])
def test_concurrent_import_setup_commit_ack_loss_cleans_only_owned_fixture(auth_settings, monkeypatch, commit_durable):
    """A lost setup acknowledgement must propagate without orphaning records."""
    engine = get_database_engine()
    original_commit = Session.commit
    captured_ids = {}
    commit_attempts = []

    def fingerprints():
        result = {}
        with engine.connect() as connection:
            for name in ("stores", "users", "store_memberships", "categories", "products"):
                table = model(name)
                rows = [dict(row) for row in connection.execute(select(table).order_by(table.c.id)).mappings()]
                encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode()
                result[name] = (len(rows), hashlib.sha256(encoded).hexdigest())
        return result

    before = fingerprints()

    def lose_commit_acknowledgement(session):
        commit_attempts.append(session)
        for item in session.identity_map.values():
            if isinstance(item, (Store, User, StoreMembership, Category, Product)):
                captured_ids[item.__tablename__] = item.id
        assert set(captured_ids) == {"stores", "users", "store_memberships", "categories", "products"}
        if commit_durable:
            original_commit(session)
        session.invalidate()
        raise OperationalError("COMMIT", None, MySQLOperationalError(2013, "Explicit synthetic lost commit acknowledgement"))

    with monkeypatch.context() as failure:
        failure.setattr(Session, "commit", lose_commit_acknowledgement)
        fixture = concurrent_import_world.__wrapped__(auth_settings)
        with pytest.raises(OperationalError) as caught:
            next(fixture)
    assert caught.value.orig.args[0] == 2013
    assert len(commit_attempts) == 1
    assert fingerprints() == before
    with engine.connect() as connection:
        for name, fixture_id in captured_ids.items():
            table = model(name)
            assert connection.scalar(select(func.count()).select_from(table).where(table.c.id == fixture_id)) == 0


def concurrent_confirm(w, items):
    barrier = Barrier(len(items))

    def submit(item):
        with TestClient(w.app) as client:
            barrier.wait(timeout=15)
            response = client.post(f"/api/imports/{item['id']}/confirm", headers=w.headers, json={"revision": item["revision"]})
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=len(items)) as executor:
        return list(executor.map(submit, items))


def test_concurrent_confirmation_of_same_import_creates_exactly_one_historical_line(concurrent_import_world):
    w = concurrent_import_world
    with TestClient(w.app) as client:
        item = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    results = concurrent_confirm(w, [item, item])
    assert [status for status, _ in results] == [200, 200], results
    assert results[0][1] == results[1][1]
    with Session(get_database_engine()) as session:
        table = model("historical_sales")
        assert session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.store_id)) == 1


def test_concurrent_overlapping_files_cannot_double_write_source_transaction(concurrent_import_world):
    w = concurrent_import_world
    with TestClient(w.app) as client:
        first = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
        second = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()], bom=True))
    results = concurrent_confirm(w, [first, second])
    assert sorted(status for status, _ in results) in ([200, 200], [200, 409]), results
    with Session(get_database_engine()) as session:
        table = model("historical_sales")
        assert session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.store_id)) == 1


def test_concurrent_conflicting_source_transactions_have_one_winner(concurrent_import_world):
    w = concurrent_import_world
    with TestClient(w.app) as client:
        first = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
        second = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row(quantity="3")]))
    results = concurrent_confirm(w, [first, second])
    assert sorted(status for status, _ in results) == [200, 409], results
    with Session(get_database_engine()) as session:
        table = model("historical_sales")
        assert session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.store_id)) == 1


@pytest.mark.parametrize("winning_action", ["confirm", "cancel", "mapping"])
def test_failed_confirmation_cannot_overwrite_a_concurrent_completed_cancelled_or_remapped_state(concurrent_import_world, monkeypatch, winning_action):
    """Release a real failed MySQL transaction, then let another request win.

    The first request waits before reacquiring the store lock for its failure
    status. This deterministically covers a real race rather than serial retry.
    """
    from app.models import HistoricalSale
    from app.services import imports

    w = concurrent_import_world
    with TestClient(w.app) as client:
        item = upload(client, w.headers, "sales", csv_bytes(SALE_HEADERS, [sale_row()]))
    failed_session = []
    rollback_finished = Event()
    winner_finished = Event()
    original_write = imports._write_row
    original_lock = imports._lock_store

    def inject_real_constraint_failure(session, context, record, row, categories):
        original_write(session, context, record, row, categories)
        if not failed_session:
            failed_session.append(session)
            pending = [pending for pending in session.new if isinstance(pending, HistoricalSale)]
            assert len(pending) == 1
            pending[0].quantity = Decimal("-1.000")

    def pause_failure_status_until_winner(session, store_id):
        if failed_session and session is failed_session[0]:
            rollback_finished.set()
            assert winner_finished.wait(timeout=15), "Concurrent winner did not complete"
        return original_lock(session, store_id)

    monkeypatch.setattr(imports, "_write_row", inject_real_constraint_failure)
    monkeypatch.setattr(imports, "_lock_store", pause_failure_status_until_winner)

    def first_request():
        with TestClient(w.app) as client:
            return client.post(f"/api/imports/{item['id']}/confirm", headers=w.headers, json={"revision": item["revision"]})

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(first_request)
        try:
            assert rollback_finished.wait(timeout=15), "Failed transaction never released its lock"
            with TestClient(w.app) as client:
                payload = {"revision": item["revision"]} if winning_action == "confirm" else {"columns": {name: name for name in SALE_HEADERS}} if winning_action == "mapping" else None
                winner = client.post(f"/api/imports/{item['id']}/{winning_action}", headers=w.headers, json=payload)
                assert winner.status_code == 200, winner.text
        finally:
            winner_finished.set()
        failed_response = future.result(timeout=15)
    assert failed_response.status_code in {200, 409, 503}, failed_response.text
    with TestClient(w.app) as client:
        persisted = detail(client, w.headers, item)
    expected = {"confirm": "COMPLETED", "cancel": "CANCELLED", "mapping": "READY"}[winning_action]
    assert persisted["status"] == expected, persisted
    if winning_action == "mapping":
        assert persisted["revision"] > item["revision"]
    with Session(get_database_engine()) as session:
        table = model("historical_sales")
        assert session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.store_id)) == (1 if winning_action == "confirm" else 0)
