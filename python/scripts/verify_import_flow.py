"""Verify real CSV/XLSX imports through Vite using UUID-owned fixtures only.

Use --pause-for-restart to keep credentials in process memory while the operator
restarts FastAPI, then press Enter to verify durable data and idempotent replay.
"""

import argparse
import csv
import io
import secrets
import sys
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook
from sqlalchemy import delete, select
from verify_auth_flow import request
from verify_inventory_flow import require_owned

from app.core.config import get_settings
from app.core.database import close_database, get_session_factory
from app.models import (
    Category,
    DatasetImport,
    DatasetImportError,
    DatasetImportRow,
    HistoricalSale,
    ImportColumnMapping,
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


def csv_bytes(headers, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def upload(token, kind, filename, content, source, *, expected=201):
    boundary = "smartstock-verify-" + uuid4().hex
    parts = []
    for key, value in [("import_type", kind), ("source_system", source)]:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
    parts.extend([content, f"\r\n--{boundary}--\r\n".encode()])
    return request("/api/imports/upload", token=token, expected=expected, method="POST",
                   raw_body=b"".join(parts), content_type=f"multipart/form-data; boundary={boundary}", timeout=120)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pause-for-restart", action="store_true")
    options = parser.parse_args()
    if get_settings().app_env != "development" or sys.flags.optimize:
        print("Run nonoptimized verification only with APP_ENV=development.")
        return 1
    nonce = uuid4().hex
    admin_email, cashier_email = f"p5-admin-{nonce}@example.com", f"p5-cashier-{nonce}@example.com"
    password, cashier_password = "Aa7!" + secrets.token_urlsafe(32), "Bb8!" + secrets.token_urlsafe(32)
    codes = [f"P5VERIFY-A-{nonce.upper()}", f"P5VERIFY-B-{nonce.upper()}"]
    source = f"verify_{nonce}"
    stores, users, import_ids = {}, {}, set()
    inventory_created = {model: set() for model in [StockReceipt, StockReceiptItem, StockMovement, InventoryBatch]}
    catalog_created = {model: set() for model in [Product, Supplier, Category]}
    expected_skus = {"P5-MILK", "P5-BREAD", "P5-RICE"}
    supplier_names = {"Temporary ABC Distributor", "Temporary Local Bakery"}
    category_names = {"Temporary Dairy", "Temporary Bakery", "Temporary Grocery"}
    stage, exit_code = "temporary identity initialization", 1

    def tracked_upload(token, kind, name, body):
        result = upload(token, kind, name, body, source)
        import_ids.add(result["id"])
        return result

    def confirm(token, record):
        return request(f"/api/imports/{record['id']}/confirm", token=token,
                       payload={"revision": record["revision"]}, timeout=120)

    try:
        tokens = []
        for code in codes:
            with get_session_factory()() as session, session.begin():
                result = initialize_admin(session, InitialAdminInput(store_code=code,
                    store_name="Temporary Phase 5 verification", full_name="Temporary import admin",
                    email=admin_email, password=password))
                require_owned(result.created_store and result.created_membership)
                require_owned(result.created_user is (not users))
                if users:
                    require_owned(result.user_id in users)
                stores[result.store_id], users[result.user_id] = code, admin_email
            tokens.append(request("/api/auth/login", payload={"email": admin_email,
                "password": password, "store_code": code})["access_token"])
        token_a, token_b = tokens
        store_a = next(iter(stores))
        stage = "supplier CSV preview and confirmation"
        supplier_headers = ["name", "phone", "email", "address"]
        supplier_rows = [["Temporary ABC Distributor", "03001234567", "abc@example.com", "Lahore"],
                         ["Temporary Local Bakery", "03007654321", "bakery@example.com", "Model Town, Lahore"]]
        suppliers = tracked_upload(token_a, "suppliers", "suppliers.csv", csv_bytes(supplier_headers, supplier_rows))
        assert suppliers["create_rows"] == 2
        assert request("/api/suppliers", token=token_a)["total"] == 0
        suppliers_done = confirm(token_a, suppliers)
        assert suppliers_done["imported_rows"] == 2 and suppliers_done["status"] == "COMPLETED"
        assert confirm(token_a, suppliers) == suppliers_done
        supplier_list = request("/api/suppliers", token=token_a)["items"]
        catalog_created[Supplier].update(row["id"] for row in supplier_list)
        assert {row["phone"] for row in supplier_list} == {"03001234567", "03007654321"}
        supplier_id = next(row["id"] for row in supplier_list if row["name"] == "Temporary ABC Distributor")

        stage = "product preview, explicit categories and mapping template"
        product_headers = ["sku", "barcode", "name", "category", "purchase_price", "selling_price", "minimum_stock", "unit", "supplier"]
        product_rows = [["P5-MILK", "000896400000001", "Temporary Milk 1 Liter", "Temporary Dairy", "250", "280", "10", "pcs", "Temporary ABC Distributor"],
                        ["P5-BREAD", "000896400000002", "Temporary Bread Large", "Temporary Bakery", "130", "150", "8", "pcs", "Temporary Local Bakery"],
                        ["P5-RICE", "000896400000003", "Temporary Rice 5 KG", "Temporary Grocery", "1500", "1650", "5", "bag", "Temporary ABC Distributor"]]
        products = tracked_upload(token_a, "products", "products.csv", csv_bytes(product_headers, product_rows))
        assert products["unresolved_rows"] == 3
        assert request("/api/products", token=token_a)["total"] == 0
        assert request("/api/categories", token=token_a)["total"] == 0
        products = request(f"/api/imports/{products['id']}/mapping", token=token_a, payload={
            "columns": {column: column for column in product_headers}, "approved_categories": sorted(category_names),
            "template_name": "Temporary product mapping", "existing_policy": "skip"})
        assert products["status"] == "READY" and products["create_rows"] == 3
        assert confirm(token_a, products)["imported_rows"] == 3
        product_list = request("/api/products", token=token_a)["items"]
        catalog_created[Product].update(row["id"] for row in product_list)
        catalog_created[Category].update(row["id"] for row in request("/api/categories", token=token_a)["items"])
        by_sku = {row["sku"]: row for row in product_list}
        assert set(by_sku) == expected_skus and by_sku["P5-MILK"]["barcode"] == "000896400000001"
        milk_id = by_sku["P5-MILK"]["id"]
        assert request("/api/imports/mapping-templates", token=token_a)["total"] == 1
        print("PASS preview-only staging, two suppliers, three products, explicit categories, phone/barcode zeros and saved mapping.")

        stage = "existing Phase 4 receiving and stock baseline"
        receipt = request("/api/inventory/receipts", token=token_a, expected=201, payload={
            "supplier_id": supplier_id, "idempotency_key": f"p5-receive-{nonce}",
            "items": [{"product_id": milk_id, "quantity_received": "10.000", "purchase_cost": "255.00", "batch_number": "P5-VERIFY-BATCH"}]})
        inventory_created[StockReceipt].add(receipt["id"])
        for item in receipt["items"]:
            inventory_created[StockReceiptItem].add(item["id"])
            inventory_created[StockMovement].add(item["movement_id"])
            inventory_created[InventoryBatch].add(item["batch_id"])
        stock_path = f"/api/inventory/products/{milk_id}/stock"
        stock_before = request(stock_path, token=token_a)
        assert stock_before["on_hand_stock"] == "10.000"
        movement_count = request("/api/inventory/movements", token=token_a)["total"]

        stage = "historical sales preview, commit and same-file protection"
        sales_headers = ["date", "invoice_number", "line_number", "sku", "barcode", "quantity", "unit_price", "discount", "on_promotion"]
        sales_rows = [["2026-01-01", "000INV-001", "001", "P5-MILK", "000896400000001", "2", "280", "0", "false"],
                      ["2026-01-01", "000INV-001", "2", "P5-BREAD", "000896400000002", "1", "150", "0", "false"],
                      ["2026-01-02", "000INV-002", "1", "P5-MILK", "000896400000001", "3", "280", "20", "true"]]
        sales_file = csv_bytes(sales_headers, sales_rows)
        sales = tracked_upload(token_a, "sales", "sales.csv", sales_file)
        assert sales["create_rows"] == 3 and sales["status"] == "READY"
        assert request("/api/historical-sales/summary", token=token_a)["records"] == 0
        sales_done = confirm(token_a, sales)
        assert sales_done["imported_rows"] == 3
        summary = request("/api/historical-sales/summary", token=token_a)
        assert (summary["records"], summary["units_sold"], summary["total_sales"]) == (3, "6.000", "1530.00")
        assert [row["date"] for row in summary["daily"]] == ["2026-01-01", "2026-01-02"]
        repeated = tracked_upload(token_a, "sales", "sales-again.csv", sales_file)
        assert repeated["duplicate_of"] == sales["id"] and repeated["duplicate_rows"] == 3 and repeated["warnings"]
        repeated_done = confirm(token_a, repeated)
        assert repeated_done["imported_rows"] == 0 and repeated_done["skipped_rows"] == 3
        assert request("/api/historical-sales/summary", token=token_a) == summary
        print("PASS historical dates, exact Decimal totals, source provenance, repeat upload warning and idempotent confirmation.")

        stage = "overlapping transactions and conflict prevention"
        overlap_rows = [sales_rows[0], ["2026-01-03", "000INV-003", "1", "P5-RICE", "000896400000003", "1", "1650", "0", "false"]]
        overlap = tracked_upload(token_a, "sales", "overlap.csv", csv_bytes(sales_headers, overlap_rows))
        assert overlap["duplicate_rows"] == 1 and overlap["create_rows"] == 1
        assert confirm(token_a, overlap)["imported_rows"] == 1
        conflict_row = [*sales_rows[0]]
        conflict_row[5] = "99"
        conflict = tracked_upload(token_a, "sales", "conflict.csv", csv_bytes(sales_headers, [conflict_row]))
        assert conflict["invalid_rows"] == 1
        assert request(f"/api/imports/{conflict['id']}/errors", token=token_a)["total"] > 0
        request(f"/api/imports/{conflict['id']}/confirm", token=token_a, expected=409, payload={"revision": conflict["revision"]})
        cancelled = request(f"/api/imports/{conflict['id']}/cancel", token=token_a, payload={})
        assert cancelled["status"] == "CANCELLED"
        assert request("/api/historical-sales/summary", token=token_a)["records"] == 4

        stage = "alternate headers, explicit updates and XLSX"
        alternate_headers = ["Product Code", "Product Name", "Category Name", "Sale Price"]
        update = tracked_upload(token_a, "products", "mapped-products.csv", csv_bytes(alternate_headers,
            [["P5-MILK", "Temporary Milk 1 Liter", "Temporary Dairy", "285.50"]]))
        assert update["invalid_rows"] == 1
        update = request(f"/api/imports/{update['id']}/mapping", token=token_a, payload={
            "columns": dict(zip(["sku", "name", "category", "selling_price"], alternate_headers, strict=True)), "existing_policy": "update"})
        assert update["update_rows"] == 1 and confirm(token_a, update)["imported_rows"] == 1
        product = request(f"/api/products/{milk_id}", token=token_a)
        assert (product["selling_price"], product["purchase_price"], product["barcode"]) == ("285.50", "250.00", "000896400000001")
        workbook = Workbook()
        workbook.active.append(supplier_headers)
        for values in supplier_rows:
            workbook.active.append(values)
        buffer = io.BytesIO()
        workbook.save(buffer)
        workbook.close()
        excel = tracked_upload(token_a, "suppliers", "suppliers.xlsx", buffer.getvalue())
        assert excel["duplicate_rows"] == 2 and confirm(token_a, excel)["imported_rows"] == 0
        assert request("/api/suppliers", token=token_a)["total"] == 2
        template = request("/api/imports/templates/sales", token=token_a, decode_json=False)
        assert template.decode("utf-8-sig").splitlines()[0].split(",") == sales_headers
        assert request(stock_path, token=token_a) == stock_before
        assert request("/api/inventory/movements", token=token_a)["total"] == movement_count
        with get_session_factory()() as session:
            persisted = session.scalars(select(HistoricalSale).where(HistoricalSale.store_id == store_a)).all()
            assert len(persisted) == 4 and all(row.source_system == source for row in persisted)
            assert any(row.invoice_number == "000INV-001" and row.line_number == "1" and row.quantity == Decimal("2.000") for row in persisted)
            assert session.get(InventoryBatch, receipt["items"][0]["batch_id"]).remaining_quantity == Decimal("10.000")
        print("PASS overlap skip/conflict safety, alternate mapping, sparse product updates, XLSX and unchanged batch/movement balances.")

        stage = "store isolation and Cashier authorization"
        request(f"/api/imports/{sales['id']}", token=token_b, expected=404)
        request(f"/api/imports/{sales['id']}/preview", token=token_b, expected=404)
        request(f"/api/imports/{sales['id']}/confirm", token=token_b, expected=404, payload={"revision": sales["revision"]})
        request(f"/api/imports/{sales['id']}/mapping", token=token_b, expected=404, payload={"columns": {"sku": "sku"}})
        assert request("/api/imports", token=token_b)["total"] == 0
        assert request("/api/historical-sales/summary", token=token_b)["records"] == 0
        cashier = request("/api/admin/users", token=token_a, expected=201, payload={"full_name": "Temporary import cashier", "email": cashier_email, "password": cashier_password})
        users[cashier["id"]] = cashier_email
        cashier_token = request("/api/auth/login", payload={"email": cashier_email, "password": cashier_password, "store_code": codes[0]})["access_token"]
        upload(cashier_token, "sales", "blocked.csv", sales_file, source, expected=403)
        request(f"/api/imports/{sales['id']}/confirm", token=cashier_token, expected=403, payload={"revision": sales["revision"]})
        request("/api/imports", token=cashier_token, expected=403)
        print("PASS current-store file/history/analytics ownership and backend-enforced ADMIN-only imports.")

        stage = "durable status and replay after restart"
        history_before = request("/api/imports?page_size=100", token=token_a)
        summary_before = request("/api/historical-sales/summary", token=token_a)
        assert history_before["total"] == len(import_ids)
        if options.pause_for_restart:
            print("RESTART_READY: temporary imports are committed; restart FastAPI, then send Enter.", flush=True)
            if not sys.stdin.readline():
                raise RuntimeError("Restart verification input closed.")
        assert request("/api/imports?page_size=100", token=token_a) == history_before
        assert request("/api/historical-sales/summary", token=token_a) == summary_before
        assert confirm(token_a, sales) == sales_done
        assert request(stock_path, token=token_a) == stock_before
        assert request("/api/imports/summary", token=token_a)["historical_sales_records"] == 4
        print("PASS persisted import history/status, historical aggregates and safe completed-confirm replay.")
        exit_code = 0
    except Exception:  # noqa: BLE001 - never print tokens, files, or SQL exceptions
        print(f"FAIL live Phase 5 verification at {stage}; sensitive details suppressed.", file=sys.stderr)
    finally:
        if stores:
            try:
                with get_session_factory()() as session, session.begin():
                    for store_id, code in stores.items():
                        store = session.get(Store, store_id)
                        require_owned(store is not None and store.code == code)
                    actual_imports = session.scalars(select(DatasetImport).where(DatasetImport.store_id.in_(stores))).all()
                    require_owned({row.id for row in actual_imports} == import_ids)
                    require_owned(all(row.source_system == source and row.created_by_user_id in users for row in actual_imports))
                    products = session.scalars(select(Product).where(Product.store_id.in_(stores))).all()
                    require_owned(all(row.sku in expected_skus for row in products))
                    require_owned(all(row.name in supplier_names for row in session.scalars(select(Supplier).where(Supplier.store_id.in_(stores)))))
                    require_owned(all(row.name in category_names for row in session.scalars(select(Category).where(Category.store_id.in_(stores)))))
                    require_owned(not session.scalars(select(StockAdjustment).where(StockAdjustment.store_id.in_(stores))).all())
                    for model, identifiers in inventory_created.items():
                        actual_ids = set(session.scalars(select(model.id).where(model.store_id.in_(stores))))
                        require_owned(actual_ids == identifiers)
                    for model, identifiers in catalog_created.items():
                        actual_ids = set(session.scalars(select(model.id).where(model.store_id.in_(stores))))
                        require_owned(actual_ids == identifiers)
                    for user_id, expected_email in users.items():
                        user = session.get(User, user_id)
                        require_owned(user is not None and user.email == expected_email)
                        require_owned(not session.scalars(select(StoreMembership).where(StoreMembership.user_id == user_id, StoreMembership.store_id.not_in(stores))).all())
                    require_owned(all(row.user_id in users for row in session.scalars(select(StoreMembership).where(StoreMembership.store_id.in_(stores)))))
                    for model in [HistoricalSale, DatasetImportRow, DatasetImportError]:
                        require_owned(all(row.dataset_import_id in import_ids for row in session.scalars(select(model).where(model.store_id.in_(stores)))))
                        session.execute(delete(model).where(model.store_id.in_(stores), model.dataset_import_id.in_(import_ids)))
                    require_owned(all(row.created_by_user_id in users for row in session.scalars(select(ImportColumnMapping).where(ImportColumnMapping.store_id.in_(stores)))))
                    session.execute(delete(ImportColumnMapping).where(ImportColumnMapping.store_id.in_(stores)))
                    for import_id in sorted(import_ids, reverse=True):
                        session.execute(delete(DatasetImport).where(DatasetImport.id == import_id, DatasetImport.store_id.in_(stores)))
                    for model in [StockReceiptItem, StockMovement, InventoryBatch, StockReceipt, Product, Supplier, Category]:
                        session.execute(delete(model).where(model.store_id.in_(stores)))
                    session.execute(delete(StoreMembership).where(StoreMembership.store_id.in_(stores), StoreMembership.user_id.in_(users)))
                    session.execute(delete(User).where(User.id.in_(users)))
                    session.execute(delete(Store).where(Store.id.in_(stores), Store.code.in_(stores.values())))
                print("Cleaned up only this run's UUID-owned staged imports, analytical rows, inventory fixture and identities.")
            except Exception:  # noqa: BLE001 - preserve fixtures if cleanup cannot be proved safe
                print("Safe cleanup stopped; preserve and inspect only this run's P5VERIFY- stores.", file=sys.stderr)
                exit_code = 1
        close_database()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
