"""Two-stage bounded imports. Staging is durable; confirmation is one transaction.

No physical inventory model is imported here. All writes serialize per store and
use current locking reads to avoid an authentication-established MySQL snapshot.
"""

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from pydantic import ValidationError
from sqlalchemy import collate, delete, func, literal, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Category,
    DatasetImport,
    DatasetImportError,
    DatasetImportRow,
    HistoricalSale,
    ImportColumnMapping,
    Product,
    Role,
    Store,
    Supplier,
)
from app.models.common import utc_now
from app.schemas.catalog import (
    CategoryCreate,
    ProductCreate,
    ProductUpdate,
    SupplierCreate,
    SupplierUpdate,
    _money,
    _quantity,
    _text,
)
from app.schemas.imports import FIELDS, MappingRequest
from app.services import catalog
from app.services.auth import AuthContext, assert_role
from app.services.import_files import MAX_CELL, MAX_COLUMNS, ImportInvalid, parse_file
from app.services.inventory import local_date


class ImportNotFound(ValueError):
    """Foreign and missing import identifiers intentionally share a response."""


class ImportConflict(ValueError):
    """An approved preview or import state conflicts with this command."""


class ImportUnavailable(ValueError):
    """A transaction failed safely; its failure is recorded without secrets."""


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


class _FileKeys(set):
    """Use the actual catalog collation, not an approximate Python casefold.

    Every unique bounded source value is weighed once per validation. Weights
    remain private transient bytes; they are never persisted or returned.
    """

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.weights = {}

    def key(self, value):
        if value is None:
            return None
        if value not in self.weights:
            self.weights[value] = self.session.scalar(select(func.weight_string(collate(literal(value), "utf8mb4_0900_ai_ci"))))
        return self.weights[value]


def _timestamp(value):
    return value.replace(tzinfo=UTC).isoformat() if value is not None else None


def detail(record: DatasetImport):
    fields = ("id", "store_id", "import_type", "original_filename", "file_checksum", "source_system", "status", "total_rows", "valid_rows", "invalid_rows", "duplicate_rows", "unresolved_rows", "create_rows", "update_rows", "skipped_rows", "imported_rows", "revision", "columns", "duplicate_of", "partial", "warnings", "error_summary")
    result = {field: getattr(record, field) for field in fields}
    result.update({key: _timestamp(getattr(record, key)) for key in ("created_at", "confirmed_at", "completed_at")})
    result.update(record.configuration)
    return result


def limits():
    settings = get_settings()
    return {"max_bytes": settings.import_max_bytes, "max_rows": settings.import_max_rows, "max_columns": MAX_COLUMNS, "max_cell_characters": MAX_CELL, "formats": ["csv", "xlsx"], "date_formats": ["ISO", "DMY"], "fields": FIELDS}


def _lock_store(session, store_id):
    session.scalar(select(Store.id).where(Store.id == store_id).with_for_update())


def _record(session, context, import_id, *, lock=False):
    statement = select(DatasetImport).where(DatasetImport.store_id == context.store.id, DatasetImport.id == import_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    record = session.scalar(statement)
    if record is None:
        raise ImportNotFound("Import not found.")
    return record


def get_import(session, context, import_id):
    admin = assert_role(session, context, Role.ADMIN)
    return detail(_record(session, admin, import_id))


def _current(session, model, *conditions):
    return session.scalars(select(model).where(*conditions).with_for_update().execution_options(populate_existing=True)).all()


def _json_model(payload):
    return payload.model_dump(mode="json", exclude_unset=isinstance(payload, (ProductUpdate, SupplierUpdate)))


def _error(row, field, code, message, *, unresolved=False):
    row.errors = [*row.errors, {"field": field, "code": code, "message": message[:500]}]
    row.status = "unresolved" if unresolved and row.status != "invalid" else "invalid"
    row.action = "reject"


def _schema_errors(row, error):
    for item in error.errors()[:20]:
        _error(row, str(item["loc"][0]) if item["loc"] else "row", "INVALID_VALUE", item["msg"])


def _cell(values, field, default=""):
    value = values.get(field, default)
    return value.strip() if isinstance(value, str) else value


def _number_cell(value):
    # Spreadsheet numeric price/quantity cells are converted through their
    # decimal text, while identifier columns require actual strings below.
    return str(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


def _identifier(value, label, maximum=100):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be stored as text to preserve leading zeros.")  # noqa: TRY004 - row validation collects safe ValueError descriptions
    cleaned = _text(value)
    if not 1 <= len(cleaned) <= maximum:
        raise ValueError(f"{label} must contain 1-{maximum} characters.")
    return cleaned


def _target_hash(row):
    return _hash({column.name: getattr(row, column.name) for column in row.__table__.columns})


def _one_name(session, model, store_id, name):
    return _current(session, model, model.store_id == store_id, model.name == name)


def _product_row(session, record, row, values, seen):
    sku = _identifier(_cell(values, "sku"), "SKU").upper()
    supplied_barcode = _cell(values, "barcode")
    barcode = _identifier(supplied_barcode, "Barcode") if supplied_barcode != "" else None
    category_name = _identifier(_cell(values, "category"), "Category", 150)
    categories = _one_name(session, Category, record.store_id, category_name)
    category = categories[0] if categories else None
    products = _current(session, Product, Product.store_id == record.store_id, Product.sku == sku)
    existing = products[0] if products else None
    policy = record.configuration["existing_policy"]
    changes = {"sku": sku, "name": _cell(values, "name"), "selling_price": _number_cell(_cell(values, "selling_price")), "category_id": category.id if category else 1}
    for field in ("barcode", "purchase_price", "minimum_stock", "unit", "description"):
        value = _cell(values, field)
        if value != "":
            changes[field] = _number_cell(value) if field in {"purchase_price", "minimum_stock"} else value
    if existing is None:
        changes.setdefault("purchase_price", "0")
        payload = ProductCreate.model_validate(changes)
    else:
        payload = ProductUpdate.model_validate(changes)
    normalized = _json_model(payload)
    normalized["category"] = category.name if category else category_name
    normalized["category_id"] = category.id if category else None
    if existing:
        normalized["target_id"] = existing.id
        normalized["target_hash"] = _target_hash(existing)
    row.normalized = normalized
    if category is None:
        approved = record.configuration["approved_categories"]
        if category_name not in approved:
            row.unresolved_category = category_name
            _error(row, "category", "UNRESOLVED_CATEGORY", "Category does not exist; explicitly approve its creation or correct the mapping.", unresolved=True)
        else:
            normalized["create_category"] = category_name
    elif not category.is_active and (existing is None or existing.category_id != category.id) and (existing is None or existing.is_active):
        _error(row, "category", "INACTIVE_CATEGORY", "Choose an active category for an active product.")
    if supplied_barcode != "":
        collisions = _current(session, Product, Product.store_id == record.store_id, Product.barcode == barcode)
        if any(existing is None or item.id != existing.id for item in collisions):
            _error(row, "barcode", "DUPLICATE_BARCODE", "Barcode already belongs to another product in this store.")
    key = ("sku", seen.key(sku))
    barcode_key = ("barcode", seen.key(barcode))
    if key in seen or (barcode is not None and barcode_key in seen):
        _error(row, "sku" if key in seen else "barcode", "DUPLICATE_FILE_KEY", "SKU or barcode is repeated within this file.")
    seen.add(key)
    if barcode is not None:
        seen.add(barcode_key)
    supplier_name = _cell(values, "supplier")
    if supplier_name != "":
        supplier_name = _identifier(supplier_name, "Supplier", 150)
        matches = _one_name(session, Supplier, record.store_id, supplier_name)
        if len(matches) != 1 or not matches[0].is_active:
            _error(row, "supplier", "UNRESOLVED_SUPPLIER", "Supplier must identify one active supplier in this store. Import suppliers first or leave this optional field blank.")
        else:
            normalized["supplier"] = supplier_name
            normalized["supplier_reference_id"] = matches[0].id
    if existing and policy == "reject":
        _error(row, "sku", "EXISTING_PRODUCT", "SKU already exists; choose skip or explicitly approve updates.")
    elif row.status == "valid":
        row.action = "skip" if existing and policy == "skip" else "update" if existing else "create"
        if row.action == "skip":
            row.status = "duplicate"


def _supplier_row(session, record, row, values, seen):
    changes = {"name": _cell(values, "name")}
    for field in ("phone", "email", "address"):
        value = _cell(values, field)
        if value != "":
            changes[field] = value
    payload = SupplierCreate.model_validate(changes)
    normalized = _json_model(payload)
    key = (seen.key(payload.name), seen.key(payload.email), seen.key(payload.phone))
    if key in seen:
        _error(row, "name", "DUPLICATE_SUPPLIER", "The same normalized supplier tuple is repeated within this file.")
    seen.add(key)
    matches = _one_name(session, Supplier, record.store_id, payload.name)
    exact = [item for item in matches if item.email == payload.email and item.phone == payload.phone]
    policy = record.configuration["existing_policy"]
    existing = exact[0] if exact else None
    if policy == "update" and existing is None:
        if len(matches) > 1:
            _error(row, "name", "AMBIGUOUS_SUPPLIER", "Multiple suppliers share this name; provide exact existing contacts or correct the source.")
        elif matches:
            existing = matches[0]
    row.normalized = normalized
    if existing:
        target_key = ("target", existing.id)
        if target_key in seen:
            _error(row, "name", "DUPLICATE_SUPPLIER_TARGET", "More than one row would update the same supplier; resolve the source before confirming.")
        seen.add(target_key)
        normalized["target_id"] = existing.id
        normalized["target_hash"] = _target_hash(existing)
        if policy == "reject":
            _error(row, "name", "EXISTING_SUPPLIER", "Supplier already exists; choose skip or explicitly approve updates.")
        elif row.status == "valid":
            row.action = "update" if policy == "update" else "skip"
            row.status = "valid" if policy == "update" else "duplicate"
            if policy == "update":
                normalized["changes"] = _json_model(SupplierUpdate.model_validate(changes))
    elif row.status == "valid":
        row.action = "create"


def _sale_row(session, record, row, values, seen):
    raw_date = _identifier(_cell(values, "date"), "Sale date", 10)
    pattern = "%Y-%m-%d" if record.configuration["date_format"] == "ISO" else "%d/%m/%Y"
    regex = r"\d{4}-\d{2}-\d{2}" if pattern == "%Y-%m-%d" else r"\d{2}/\d{2}/\d{4}"
    if not re.fullmatch(regex, raw_date):
        raise ValueError("Date must match the explicitly selected ISO YYYY-MM-DD or DMY DD/MM/YYYY format.")
    try:
        sale_date = datetime.strptime(raw_date, pattern).date()
    except ValueError:
        raise ValueError("Sale date is not a valid calendar date.") from None
    if sale_date.year < 1000:
        raise ValueError("Sale date must be within MySQL's supported range, 1000-01-01 through 9999-12-31.")
    invoice = _identifier(_cell(values, "invoice_number"), "Invoice number", 128)
    line = _cell(values, "line_number")
    if isinstance(line, int) and not isinstance(line, bool):
        line = str(line)
    if not isinstance(line, str) or not re.fullmatch(r"[0-9]{1,32}", line) or int(line) <= 0:
        raise ValueError("Invoice line number must be a positive integer, with at most 32 digits.")
    line = str(int(line))
    quantity = _quantity(_number_cell(_cell(values, "quantity")))
    if quantity <= 0:
        raise ValueError("Sale quantity must be positive.")
    price = _money(_number_cell(_cell(values, "unit_price")))
    discount = _money(_number_cell(_cell(values, "discount", "0") or "0"))
    if discount > quantity * price:
        raise ValueError("Line-total discount cannot exceed quantity multiplied by unit price.")
    promotion = _cell(values, "on_promotion", "false")
    if isinstance(promotion, bool):
        promoted = promotion
    elif str(promotion or "false").lower() in {"true", "false", "1", "0"}:
        promoted = str(promotion).lower() in {"true", "1"}
    else:
        raise ValueError("Promotion must be true, false, 1 or 0.")
    sku, barcode = _cell(values, "sku"), _cell(values, "barcode")
    if sku == "" and barcode == "":
        raise ValueError("Provide a SKU or barcode for the sale.")
    by_sku = by_barcode = None
    if sku != "":
        sku = _identifier(sku, "SKU").upper()
        found = _current(session, Product, Product.store_id == record.store_id, Product.sku == sku)
        by_sku = found[0] if found else None
    if barcode != "":
        barcode = _identifier(barcode, "Barcode")
        found = _current(session, Product, Product.store_id == record.store_id, Product.barcode == barcode)
        by_barcode = found[0] if found else None
    if sku != "" and barcode != "" and (by_sku is not None or by_barcode is not None) and (by_sku is None or by_barcode is None or by_sku.id != by_barcode.id):
        _error(row, "sku", "IDENTIFIER_CONFLICT", "SKU and barcode must both identify the same product; correct the identifiers or explicitly map only one identifier column.")
        return
    product = by_sku or by_barcode
    mapped_id = record.configuration["product_mappings"].get(str(row.row_number))
    mapped_product = None
    if mapped_id is not None:
        matches = _current(session, Product, Product.store_id == record.store_id, Product.id == mapped_id)
        if not matches:
            raise ValueError("Mapped product must belong to the current store.")
        mapped_product = matches[0]
        if product is not None and mapped_product.id != product.id:
            raise ValueError("Explicit product mapping disagrees with the known source identifiers; correct the file or mapping.")
    if product is None:
        if mapped_product is not None:
            product = mapped_product
        else:
            row.unresolved_product = str(sku or barcode)[:255]
            _error(row, "sku", "UNRESOLVED_PRODUCT", "Product was not found in this store; explicitly map this row to an existing product or reject the row.", unresolved=True)
            return
    normalized = {"product_id": product.id, "product_name": product.name, "sku": product.sku, "barcode": product.barcode, "sale_date": sale_date.isoformat(), "invoice_number": invoice, "line_number": line, "quantity": format(quantity, ".3f"), "unit_price": format(price, ".2f"), "discount": format(discount, ".2f"), "promotion_active": promoted, "source_system": record.source_system}
    value = {key: normalized[key] for key in ("product_id", "sale_date", "quantity", "unit_price", "discount", "promotion_active")}
    normalized["value_hash"] = _hash(value)
    row.normalized = normalized
    key = (invoice, line)
    previous = seen.get(key)
    if previous is not None:
        if previous == normalized["value_hash"]:
            row.status, row.action = "duplicate", "skip"
        else:
            _error(row, "invoice_number", "TRANSACTION_CONFLICT", "The same source invoice/line has different values within this file.")
        return
    seen[key] = normalized["value_hash"]
    matches = _current(session, HistoricalSale, HistoricalSale.store_id == record.store_id, HistoricalSale.source_system == record.source_system, HistoricalSale.invoice_number == invoice, HistoricalSale.line_number == line)
    if matches:
        if matches[0].value_hash == normalized["value_hash"]:
            row.status, row.action = "duplicate", "skip"
        else:
            _error(row, "invoice_number", "TRANSACTION_CONFLICT", "This source invoice/line already exists with different values; history is never overwritten.")
    else:
        row.action = "create"


def _validate(session, record):
    config = record.configuration
    mapping = config["mapping"]
    allowed = set(FIELDS[record.import_type]["required"] + FIELDS[record.import_type]["optional"])
    if set(mapping) - allowed or any(value not in record.columns for value in mapping.values()) or len(set(mapping.values())) != len(mapping):
        raise ImportInvalid("Column mapping must use supported fields and distinct exact uploaded headers.")
    missing = set(FIELDS[record.import_type]["required"]) - mapping.keys()
    if record.import_type == "sales" and not ({"sku", "barcode"} & mapping.keys()):
        missing.add("sku or barcode")
    rows = _current(session, DatasetImportRow, DatasetImportRow.store_id == record.store_id, DatasetImportRow.dataset_import_id == record.id)
    rows.sort(key=lambda row: row.row_number)
    row_numbers = {row.row_number for row in rows}
    if not set(config["rejected_rows"]).issubset(row_numbers) or any(not key.isdecimal() or int(key) not in row_numbers for key in config["product_mappings"]):
        raise ImportInvalid("Row resolutions must refer to rows in this import.")
    if record.import_type != "sales" and (config["product_mappings"] or config["rejected_rows"]):
        raise ImportInvalid("Explicit product mapping and row rejection are for sales imports only.")
    if record.import_type == "sales" and config["allow_partial"]:
        raise ImportInvalid("Sales require all blocking errors resolved. Reject specific rows explicitly instead of partial import.")
    seen = {} if record.import_type == "sales" else _FileKeys(session)
    session.execute(delete(DatasetImportError).where(DatasetImportError.store_id == record.store_id, DatasetImportError.dataset_import_id == record.id))
    for row in rows:
        row.normalized, row.errors = {}, []
        row.unresolved_category = row.unresolved_product = None
        row.status, row.action = "valid", "create"
        if row.row_number in config["rejected_rows"]:
            row.status, row.action = "rejected", "skip"
        elif missing:
            _error(row, "columns", "MISSING_COLUMNS", "Map required columns: " + ", ".join(sorted(missing)))
        else:
            values = {field: row.original[header] for field, header in mapping.items()}
            try:
                {"products": _product_row, "suppliers": _supplier_row, "sales": _sale_row}[record.import_type](session, record, row, values, seen)
            except ValidationError as error:
                _schema_errors(row, error)
            except ValueError as error:
                _error(row, "row", "INVALID_VALUE", str(error))
        for error in row.errors:
            session.add(DatasetImportError(store_id=record.store_id, dataset_import_id=record.id, row_number=row.row_number, **error))
    record.valid_rows = sum(row.status in {"valid", "duplicate"} for row in rows)
    record.invalid_rows = sum(row.status == "invalid" for row in rows)
    record.unresolved_rows = sum(row.status == "unresolved" for row in rows)
    record.duplicate_rows = sum(row.status == "duplicate" for row in rows)
    record.create_rows = sum(row.action == "create" and row.status == "valid" for row in rows)
    record.update_rows = sum(row.action == "update" and row.status == "valid" for row in rows)
    record.skipped_rows = sum(row.action == "skip" for row in rows)
    blocking = record.invalid_rows + record.unresolved_rows
    record.error_summary = f"{blocking} rows require correction or explicit rejection." if blocking else None
    record.status = "READY" if not blocking or (config["allow_partial"] and record.import_type != "sales" and record.create_rows + record.update_rows > 0) else "UPLOADED"
    record.preview_hash = _hash([{key: getattr(row, key) for key in ("row_number", "normalized", "status", "action", "errors")} for row in rows])
    return rows


def upload(session: Session, context: AuthContext, *, filename, content, import_type, source_system="store_export"):
    admin = assert_role(session, context, Role.ADMIN)
    if import_type not in FIELDS:
        raise ImportInvalid("Select products, suppliers or sales.")
    if len(content) > get_settings().import_max_bytes:
        raise ImportInvalid("The file exceeds the configured byte limit.")
    try:
        source_system = _identifier(source_system, "Source system", 64)
    except ValueError as error:
        raise ImportInvalid(str(error)) from None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", source_system):
        raise ImportInvalid("Source system must use letters, numbers, dots, underscores or hyphens.")
    headers, rows = parse_file(filename, content, max_rows=get_settings().import_max_rows)
    _lock_store(session, admin.store.id)
    checksum = hashlib.sha256(content).hexdigest()
    previous = session.scalar(select(DatasetImport).where(DatasetImport.store_id == admin.store.id, DatasetImport.import_type == import_type, DatasetImport.file_checksum == checksum).order_by(DatasetImport.id.desc()).limit(1).with_for_update())
    allowed = FIELDS[import_type]["required"] + FIELDS[import_type]["optional"]
    mapping = {field: field for field in allowed if field in headers}
    configuration = {"mapping": mapping, "existing_policy": "skip", "allow_partial": False, "approved_categories": [], "product_mappings": {}, "rejected_rows": [], "date_format": "ISO"}
    warnings = []
    if previous:
        warnings.append("An identical file was previously uploaded for this store/type. Review the previous import and duplicate actions before confirming.")
    if import_type == "products" and "supplier" in mapping:
        warnings.append("Supplier values are validated and retained as source provenance only; the existing product catalog has no supplier association. No purchases or stock are created.")
    record = DatasetImport(store_id=admin.store.id, import_type=import_type, original_filename=filename, file_checksum=checksum, source_system=source_system, columns=headers, configuration=configuration, total_rows=len(rows), created_by_user_id=admin.user.id, duplicate_of=previous.id if previous else None, warnings=warnings)
    session.add(record)
    session.flush()
    session.add_all([DatasetImportRow(store_id=admin.store.id, dataset_import_id=record.id, row_number=number, original=values) for number, values in rows])
    session.flush()
    _validate(session, record)
    session.commit()
    session.refresh(record)
    return detail(record)


def map_columns(session, context, import_id, payload: MappingRequest):
    admin = assert_role(session, context, Role.ADMIN)
    _lock_store(session, admin.store.id)
    record = _record(session, admin, import_id, lock=True)
    if record.status in {"COMPLETED", "CANCELLED"}:
        raise ImportConflict("Completed or cancelled imports cannot be remapped.")
    config = payload.model_dump(exclude={"columns", "template_name"})
    config["mapping"] = payload.columns
    record.configuration = config
    _validate(session, record)
    record.revision += 1
    if payload.template_name:
        existing = _current(session, ImportColumnMapping, ImportColumnMapping.store_id == admin.store.id, ImportColumnMapping.import_type == record.import_type, ImportColumnMapping.name == payload.template_name)
        if existing:
            template = existing[0]
            template.columns, template.date_format = payload.columns, payload.date_format
        else:
            session.add(ImportColumnMapping(store_id=admin.store.id, import_type=record.import_type, name=payload.template_name, columns=payload.columns, date_format=payload.date_format, created_by_user_id=admin.user.id))
    session.commit()
    return detail(record)


def _write_row(session, context, record, row, created_categories):
    values = dict(row.normalized)
    if record.import_type == "products":
        category_id = values.get("category_id")
        if category_id is None:
            name = values["create_category"]
            if name not in created_categories:
                # A preceding row may have created a collating-equivalent name.
                matches = _one_name(session, Category, record.store_id, name)
                created_categories[name] = matches[0].id if matches else catalog.create_category(session, context, CategoryCreate(name=name), commit=False).id
            category_id = created_categories[name]
        allowed = set(ProductCreate.model_fields)
        changes = {key: value for key, value in values.items() if key in allowed}
        changes["category_id"] = category_id
        if row.action == "update":
            catalog.update_product(session, context, values["target_id"], ProductUpdate.model_validate(changes), commit=False)
        else:
            catalog.create_product(session, context, ProductCreate.model_validate(changes), commit=False)
    elif record.import_type == "suppliers":
        if row.action == "update":
            catalog.update_supplier(session, context, values["target_id"], SupplierUpdate.model_validate(values["changes"]), commit=False)
        else:
            catalog.create_supplier(session, context, SupplierCreate.model_validate({key: value for key, value in values.items() if key in SupplierCreate.model_fields}), commit=False)
    else:
        fields = {key: values[key] for key in ("product_id", "invoice_number", "line_number", "promotion_active", "source_system", "value_hash")}
        fields.update({key: Decimal(values[key]) for key in ("quantity", "unit_price", "discount")})
        session.add(HistoricalSale(store_id=record.store_id, dataset_import_id=record.id, source_row_number=row.row_number, sale_date=date.fromisoformat(values["sale_date"]), **fields))


def confirm(session, context, import_id, revision):
    admin = assert_role(session, context, Role.ADMIN)
    store_id = admin.store.id
    _lock_store(session, store_id)
    record = _record(session, admin, import_id, lock=True)
    if record.status == "COMPLETED":
        result = detail(record)
        session.commit()
        return result
    if record.status == "CANCELLED":
        raise ImportConflict("Cancelled imports cannot be confirmed.")
    if record.revision != revision:
        raise ImportConflict("The preview has changed. Refresh and review it before confirming.")
    previous = record.preview_hash
    rows = _validate(session, record)
    if record.preview_hash != previous:
        record.revision += 1
        session.commit()
        raise ImportConflict("Catalog or historical data changed since preview. Refresh and review the updated preview before confirming.")
    if record.status != "READY":
        session.commit()
        if any(error["code"] == "TRANSACTION_CONFLICT" for row in rows for error in row.errors):
            raise ImportConflict("Source transaction keys conflict with historical values; resolve the preview before confirming.")
        raise ImportInvalid("Resolve all blocking validation errors, or explicitly enable the supported partial catalog policy, before confirming.")
    try:
        record.status, record.confirmed_at = "IMPORTING", utc_now()
        categories = {}
        for row in rows:
            if row.status == "valid" and row.action in {"create", "update"}:
                _write_row(session, admin, record, row, categories)
        record.imported_rows = record.create_rows + record.update_rows
        record.partial = bool(record.invalid_rows or record.unresolved_rows or record.configuration["rejected_rows"])
        record.skipped_rows += record.invalid_rows + record.unresolved_rows
        record.status, record.completed_at = "COMPLETED", utc_now()
        if record.partial:
            record.error_summary = f"Partial import: {record.imported_rows} saved; {record.skipped_rows} skipped. Review row errors and explicit rejections."
        session.flush()
        session.refresh(record)
        result = detail(record)
        session.commit()
        return result
    except (SQLAlchemyError, catalog.CatalogConflict, catalog.CatalogInvalid, catalog.CatalogNotFound):
        session.rollback()
        # Record failure in a separate transaction only after every business
        # write was rolled back. A retry still revalidates the same staging data.
        _lock_store(session, store_id)
        failed = _record(session, admin, import_id, lock=True)
        if failed.status == "COMPLETED":
            result = detail(failed)
            session.commit()
            return result
        if failed.status == "CANCELLED" or failed.revision != revision:
            session.commit()
            raise ImportConflict("The import changed while the failed confirmation rolled back. Refresh its current status before retrying.") from None
        failed.status = "FAILED"
        failed.error_summary = "Confirmation failed and all business changes were rolled back. Review and retry this import; no credentials or SQL details are exposed."
        session.commit()
        raise ImportUnavailable("Import confirmation failed safely; no business changes were committed. Retry after reviewing the persisted import status.") from None


def cancel(session, context, import_id):
    admin = assert_role(session, context, Role.ADMIN)
    _lock_store(session, admin.store.id)
    record = _record(session, admin, import_id, lock=True)
    if record.status == "COMPLETED":
        raise ImportConflict("Completed imports cannot be cancelled or undone through staging.")
    record.status = "CANCELLED"
    session.commit()
    return detail(record)


def _page(session, statement, count_statement, *, page, page_size, serialize):
    total = int(session.scalar(count_statement) or 0)
    items = session.scalars(statement.offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [serialize(item) for item in items], "page": page, "page_size": page_size, "total": total, "total_pages": (total + page_size - 1) // page_size}


def history(session, context, *, page=1, page_size=20, import_type=None, status=None):
    admin = assert_role(session, context, Role.ADMIN)
    conditions = [DatasetImport.store_id == admin.store.id]
    if import_type:
        conditions.append(DatasetImport.import_type == import_type)
    if status:
        conditions.append(DatasetImport.status == status)
    return _page(session, select(DatasetImport).where(*conditions).order_by(DatasetImport.id.desc()), select(func.count()).select_from(DatasetImport).where(*conditions), page=page, page_size=page_size, serialize=detail)


def preview(session, context, import_id, *, page=1, page_size=20, filter="all"):
    admin = assert_role(session, context, Role.ADMIN)
    record = _record(session, admin, import_id)
    conditions = [DatasetImportRow.store_id == admin.store.id, DatasetImportRow.dataset_import_id == record.id]
    if filter != "all":
        conditions.append(DatasetImportRow.status == {"duplicates": "duplicate"}.get(filter, filter))
    keys = ("row_number", "original", "normalized", "status", "action", "errors", "unresolved_category", "unresolved_product")
    result = _page(session, select(DatasetImportRow).where(*conditions).order_by(DatasetImportRow.row_number), select(func.count()).select_from(DatasetImportRow).where(*conditions), page=page, page_size=page_size, serialize=lambda row: {key: getattr(row, key) for key in keys})
    result["import"] = detail(record)
    return result


def errors(session, context, import_id, *, page=1, page_size=20):
    admin = assert_role(session, context, Role.ADMIN)
    record = _record(session, admin, import_id)
    conditions = [DatasetImportError.store_id == admin.store.id, DatasetImportError.dataset_import_id == record.id]
    return _page(session, select(DatasetImportError).where(*conditions).order_by(DatasetImportError.row_number, DatasetImportError.id), select(func.count()).select_from(DatasetImportError).where(*conditions), page=page, page_size=page_size, serialize=lambda item: {key: getattr(item, key) for key in ("row_number", "field", "code", "message")})


def mapping_templates(session, context, *, page=1, page_size=20, import_type=None):
    admin = assert_role(session, context, Role.ADMIN)
    conditions = [ImportColumnMapping.store_id == admin.store.id]
    if import_type:
        conditions.append(ImportColumnMapping.import_type == import_type)
    return _page(session, select(ImportColumnMapping).where(*conditions).order_by(ImportColumnMapping.name, ImportColumnMapping.id), select(func.count()).select_from(ImportColumnMapping).where(*conditions), page=page, page_size=page_size, serialize=lambda item: {key: getattr(item, key) for key in ("id", "name", "import_type", "columns", "date_format")})


def summary(session, context):
    admin = assert_role(session, context, Role.ADMIN)
    scope = DatasetImport.store_id == admin.store.id
    completed = scope & (DatasetImport.status == "COMPLETED")
    return {"total_completed_imports": int(session.scalar(select(func.count()).select_from(DatasetImport).where(completed)) or 0), "last_import_at": _timestamp(session.scalar(select(func.max(DatasetImport.completed_at)).where(completed))), "historical_sales_records": int(session.scalar(select(func.count()).select_from(HistoricalSale).where(HistoricalSale.store_id == admin.store.id)) or 0), "failed_imports": int(session.scalar(select(func.count()).select_from(DatasetImport).where(scope, DatasetImport.status == "FAILED")) or 0)}


def sales_summary(session, context, *, from_date=None, to_date=None, product_id=None):
    admin = assert_role(session, context, Role.ADMIN)
    conditions = [HistoricalSale.store_id == admin.store.id]
    if product_id is not None:
        if not _current(session, Product, Product.id == product_id, Product.store_id == admin.store.id):
            raise ImportNotFound("Product not found.")
        conditions.append(HistoricalSale.product_id == product_id)
    latest = session.scalar(select(func.max(HistoricalSale.sale_date)).where(*conditions))
    end = to_date or latest or local_date(admin.store)
    start = from_date or end - timedelta(days=min(89, end.toordinal() - 1))
    if start > end or (end - start).days > 365:
        raise ImportInvalid("Choose an inclusive date range of at most 366 days, with from_date before to_date.")
    conditions.extend([HistoricalSale.sale_date >= start, HistoricalSale.sale_date <= end])
    query = select(HistoricalSale.sale_date, func.count(), func.sum(HistoricalSale.quantity), func.sum(HistoricalSale.quantity * HistoricalSale.unit_price - HistoricalSale.discount)).where(*conditions).group_by(HistoricalSale.sale_date).order_by(HistoricalSale.sale_date)
    daily, units, amount, count = [], Decimal(0), Decimal(0), 0
    for day, records, quantity, money in session.execute(query):
        quantity, money = Decimal(quantity), Decimal(money)
        daily.append({"date": day.isoformat(), "records": int(records), "units_sold": format(quantity, ".3f"), "total_sales": format(money.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")})
        units, amount, count = units + quantity, amount + money, count + int(records)
    return {"records": count, "units_sold": format(units, ".3f"), "total_sales": format(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f"), "from_date": start.isoformat(), "to_date": end.isoformat(), "daily": daily}
