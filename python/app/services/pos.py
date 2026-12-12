"""Authoritative cash sales: one transaction, existing store lock, exact FEFO.

Imported history and ML metadata are intentionally absent from this module.
Completed documents are never edited; returns append compensating evidence.
"""

import hashlib
import json
from datetime import UTC
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import (
    InventoryBatch,
    Product,
    Role,
    StockMovement,
    Store,
    StoreMembership,
    User,
)
from app.models.common import utc_now
from app.models.pos import (
    PosReturn,
    PosReturnAllocation,
    PosReturnItem,
    PosSale,
    PosSaleBatchAllocation,
    PosSaleItem,
)
from app.schemas.catalog import _quantity, _text
from app.services import inventory
from app.services.auth import (
    AuthContext,
    InvalidCredentials,
    PermissionDenied,
    assert_role,
)

ZERO = Decimal("0.000")
MAX_MONEY = Decimal("9999999999.99")
SUMMARY_WARNINGS = [
    "POS_LIVE cash events only; imported history is a separate source and is not summed.",
    "Refunds are dated on the return day, not silently assigned to the original sale day.",
    "Missing dates are not zero-demand evidence. No close-day, all-till completeness or latent demand is claimed.",
]


class PosError(ValueError):
    """A safe public domain error with a stable machine-readable code."""

    def __init__(self, message, *, code="POS_INVALID", status_code=422):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _fail(message, code, status=422):
    raise PosError(message, code=code, status_code=status)


def _money(value):
    return format(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")


def _qty(value):
    return format(Decimal(value), ".3f")


def _timestamp(value):
    return value.replace(tzinfo=UTC).isoformat()


def _current(query, lock=False):
    return query.with_for_update().execution_options(populate_existing=True) if lock else query


def _rows(session, model, store_id, *, lock=False, **filters):
    query = select(model).where(model.store_id == store_id)
    for name, value in filters.items():
        query = query.where(getattr(model, name) == value)
    return session.scalars(_current(query.order_by(model.id), lock)).all()


def _sale(session, reader, sale_id, *, lock=False):
    query = select(PosSale).where(PosSale.id == sale_id, PosSale.store_id == reader.store.id)
    if reader.role == Role.CASHIER:
        query = query.where(PosSale.created_by_user_id == reader.user.id)
    row = session.scalar(_current(query, lock))
    if row is None:
        _fail("Sale not found.", "NOT_FOUND", 404)
    return row


def _transaction(session, context, operation, *, admin=False):
    """At most three whole-transaction attempts for MySQL 1205/1213 only.

    Existing inventory writes hold this same store row before products/batches.
    Authentication and key replay are checked again on every attempt.
    """
    for attempt in range(3):
        try:
            reader = assert_role(session, context, *( (Role.ADMIN,) if admin else (Role.ADMIN, Role.CASHIER) ))
            inventory._lock_store(session, reader.store.id)
            # A waiter must not authorize replay from authentication's earlier
            # REPEATABLE READ snapshot. Current identity locks also prevent a
            # disable/role edit from racing the remainder of this transaction.
            user = session.scalar(_current(select(User).where(User.id == reader.user.id), True))
            store = session.scalar(_current(select(Store).where(Store.id == reader.store.id), True))
            membership = session.scalar(_current(select(StoreMembership).where(
                StoreMembership.user_id == reader.user.id, StoreMembership.store_id == reader.store.id,
            ), True))
            if user is None or store is None or membership is None or not all((user.is_active, store.is_active, membership.is_active)):
                raise InvalidCredentials("Invalid authentication credentials.")
            if membership.role not in ((Role.ADMIN,) if admin else (Role.ADMIN, Role.CASHIER)):
                raise PermissionDenied("You do not have permission to perform this action.")
            reader = AuthContext(user=user, store=store, membership=membership)
            result = operation(reader)
            session.commit()
            return result
        except OperationalError as error:
            session.rollback()
            code = getattr(error.orig, "args", (None,))[0]
            if code not in {1205, 1213}:
                raise
            if attempt == 2:
                _fail("The checkout is busy. Retry the same operation key and payload.", "TRANSACTION_BUSY", 503)
        except IntegrityError:
            session.rollback()
            _fail("The operation conflicts with existing transaction evidence. Recover or retry the same key.", "TRANSACTION_CONFLICT", 409)
        except Exception:
            session.rollback()
            raise
    raise RuntimeError("Unreachable transaction attempt")


def _normalized_items(items, *, reviewed=False):
    """First scan order is meaningful; equivalent quantities canonicalize."""
    merged = {}
    for item in items:
        if item.product_id not in merged:
            merged[item.product_id] = {"product_id": item.product_id, "quantity": ZERO}
            if reviewed:
                merged[item.product_id]["reviewed_unit_price"] = item.reviewed_unit_price
        entry = merged[item.product_id]
        if reviewed and entry["reviewed_unit_price"] != item.reviewed_unit_price:
            _fail("Repeated scans must have the same reviewed price.", "PRICE_REVIEW_INVALID")
        try:
            entry["quantity"] = _quantity(entry["quantity"] + item.quantity)
        except ValueError:
            _fail("The combined quantity exceeds the supported range.", "QUANTITY_OVERFLOW")
    return list(merged.values())


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _sale_hash(payload, items):
    return _fingerprint({
        "items": [{"product_id": row["product_id"], "quantity": _qty(row["quantity"]),
                   "reviewed_unit_price": _money(row["reviewed_unit_price"])} for row in items],
        "reviewed_total": _money(payload.reviewed_total), "cash_tendered": _money(payload.cash_tendered),
    })


def _products(session, reader, ids, *, lock=False):
    result = {}
    for product_id in sorted(ids):
        row = session.scalar(_current(select(Product).where(Product.id == product_id, Product.store_id == reader.store.id), lock))
        if row is None:
            _fail("Product not found.", "NOT_FOUND", 404)
        if not row.is_active:
            _fail("Choose an active product.", "INACTIVE_PRODUCT")
        result[product_id] = row
    return result


def _plan(session, reader, product_id, quantity, *, lock=False):
    # Initialization is distinct from a real zero balance. Current reads are
    # essential after a waiting writer acquired the existing store lock.
    initialized = session.scalar(_current(select(InventoryBatch.id).where(
        InventoryBatch.store_id == reader.store.id, InventoryBatch.product_id == product_id,
    ).order_by(InventoryBatch.expiry_date.is_(None), InventoryBatch.expiry_date, InventoryBatch.id).limit(1), lock))
    if initialized is None:
        _fail("Physical stock has not been initialized for this product.", "STOCK_NOT_INITIALIZED")
    try:
        return inventory.plan_batch_allocation(session, reader, product_id, quantity, lock=lock)
    except inventory.InventoryConflict:
        _fail("Insufficient sellable stock; expired batches are excluded.", "INSUFFICIENT_STOCK", 409)


def _priced_lines(session, reader, items, *, lock=False, reviewed=False):
    products = _products(session, reader, {row["product_id"] for row in items}, lock=lock)
    plans, lines, subtotal = {}, [], Decimal("0.00")
    # Products and then batches use deterministic order, independently of scans.
    for product_id in sorted(products):
        item = next(row for row in items if row["product_id"] == product_id)
        plans[product_id] = _plan(session, reader, product_id, item["quantity"], lock=lock)
    for item in items:
        product = products[item["product_id"]]
        if reviewed and item["reviewed_unit_price"] != product.selling_price:
            _fail("A reviewed product price changed. Obtain a fresh quote and explicitly confirm it.", "PRICE_CHANGED", 409)
        amount = (product.selling_price * item["quantity"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subtotal += amount
        if amount > MAX_MONEY or subtotal > MAX_MONEY:
            _fail("The sale total exceeds the supported monetary range.", "TOTAL_OVERFLOW")
        stock = inventory.get_product_stock(session, reader, product.id)
        lines.append({"product_id": product.id, "product_name": product.name, "sku": product.sku,
                      "barcode": product.barcode, "unit": product.unit, "quantity": _qty(item["quantity"]),
                      "unit_price": _money(product.selling_price), "line_total": _money(amount),
                      "sellable_stock": stock.sellable_stock, "inventory_initialized": stock.inventory_initialized})
    return lines, subtotal, plans


def quote(session, context, payload):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    lines, total, _ = _priced_lines(session, reader, _normalized_items(payload.items))
    return {"currency": "PKR", "payment_method": "CASH", "tax": "0.00", "subtotal": _money(total),
            "total": _money(total), "store_date": inventory.local_date(reader.store).isoformat(),
            "quoted_at": _timestamp(utc_now()), "items": lines,
            "warnings": ["Point-in-time preview only. Posting rechecks stock and reviewed prices under locks.",
                         "Cash only; no discounts, surcharge or configured tax. Local development tax policy is zero."]}


def _return_response(session, document, *, lock=False):
    items = []
    for item in _rows(session, PosReturnItem, document.store_id, lock=lock, return_id=document.id):
        allocations = []
        for allocation in _rows(session, PosReturnAllocation, document.store_id, lock=lock, return_item_id=item.id):
            movement = session.scalar(_current(select(StockMovement.id).where(
                StockMovement.store_id == document.store_id, StockMovement.pos_return_allocation_id == allocation.id,
            ), lock))
            allocations.append({"id": allocation.id, "sale_allocation_id": allocation.sale_allocation_id,
                                "batch_id": allocation.batch_id, "quantity": _qty(allocation.quantity),
                                "restocked": allocation.restocked, "movement_id": movement})
        items.append({"id": item.id, "sale_item_id": item.sale_item_id, "product_id": item.product_id,
                      "quantity": _qty(item.quantity), "refund_amount": _money(item.refund_amount),
                      "restock": item.restock, "condition": item.item_condition, "allocations": allocations})
    return {"id": document.id, "sale_id": document.sale_id, "idempotency_key": document.idempotency_key,
            "reason": document.reason, "business_date": document.business_date.isoformat(),
            "created_at": _timestamp(document.created_at), "created_by_user_id": document.created_by_user_id,
            "created_by_name": document.created_by_name, "refund_amount": _money(document.refund_amount),
            "payment_method": "CASH", "items": items}


def _receipt(session, sale, *, lock=False):
    return_rows = _rows(session, PosReturn, sale.store_id, lock=lock, sale_id=sale.id)
    returns = [_return_response(session, row, lock=lock) for row in return_rows]
    returned, refunded = {}, {}
    for document in returns:
        for row in document["items"]:
            returned[row["sale_item_id"]] = returned.get(row["sale_item_id"], ZERO) + Decimal(row["quantity"])
            refunded[row["sale_item_id"]] = refunded.get(row["sale_item_id"], ZERO) + Decimal(row["refund_amount"])
    items = []
    for item in _rows(session, PosSaleItem, sale.store_id, lock=lock, sale_id=sale.id):
        allocations = []
        for allocation in _rows(session, PosSaleBatchAllocation, sale.store_id, lock=lock, sale_item_id=item.id):
            movement = session.scalar(_current(select(StockMovement.id).where(
                StockMovement.store_id == sale.store_id, StockMovement.pos_sale_allocation_id == allocation.id,
            ), lock))
            allocations.append({"id": allocation.id, "batch_id": allocation.batch_id,
                                "batch_number": allocation.batch_number,
                                "expiry_date": allocation.expiry_date.isoformat() if allocation.expiry_date else None,
                                "quantity": _qty(allocation.quantity), "movement_id": movement})
        items.append({"id": item.id, "position": item.position, "product_id": item.product_id,
                      "product_name": item.product_name, "sku": item.sku, "barcode": item.barcode,
                      "unit": item.unit, "quantity": _qty(item.quantity), "unit_price": _money(item.unit_price),
                      "line_total": _money(item.line_total), "returned_quantity": _qty(returned.get(item.id, ZERO)),
                      "refunded_amount": _money(refunded.get(item.id, ZERO)),
                      "returnable_quantity": _qty(item.quantity - returned.get(item.id, ZERO)), "allocations": allocations})
    refunded_total = sum((row.refund_amount for row in return_rows), Decimal("0.00"))
    return {"id": sale.id, "store_id": sale.store_id, "receipt_number": sale.receipt_number,
            "idempotency_key": sale.idempotency_key, "status": sale.status, "source_kind": sale.source_kind,
            "business_date": sale.business_date.isoformat(), "created_at": _timestamp(sale.created_at),
            "created_by_user_id": sale.created_by_user_id, "created_by_name": sale.created_by_name,
            "store_name": sale.store_name, "currency": sale.currency, "payment_method": sale.payment_method,
            "subtotal": _money(sale.subtotal), "tax": _money(sale.tax), "total": _money(sale.total),
            "cash_tendered": _money(sale.cash_tendered), "change": _money(sale.cash_change),
            "items": sorted(items, key=lambda row: row["position"]), "returns": returns,
            "refunded_total": _money(refunded_total), "net_total": _money(sale.total - refunded_total)}


def create_sale(session, context, payload):
    normalized = _normalized_items(payload.items, reviewed=True)
    fingerprint = _sale_hash(payload, normalized)

    def post(reader):
        existing = session.scalar(_current(select(PosSale).where(
            PosSale.store_id == reader.store.id, PosSale.idempotency_key == payload.idempotency_key,
        ), True))
        if existing is not None:
            if reader.role == Role.CASHIER and existing.created_by_user_id != reader.user.id:
                _fail("Sale not found.", "NOT_FOUND", 404)
            if existing.payload_hash != fingerprint:
                _fail("This operation key was already used with a different request.", "IDEMPOTENCY_CONFLICT", 409)
            return existing.receipt_snapshot, True
        lines, total, plans = _priced_lines(session, reader, normalized, lock=True, reviewed=True)
        if total != payload.reviewed_total:
            _fail("The reviewed total changed. Obtain a fresh quote and explicitly confirm it.", "PRICE_CHANGED", 409)
        if payload.cash_tendered < total:
            _fail("Cash tendered must cover the full sale total.", "INSUFFICIENT_CASH")
        today = inventory.local_date(reader.store)
        sale = PosSale(store_id=reader.store.id, receipt_number=f"SS-{today:%Y%m%d}-{uuid4().hex}",
                       idempotency_key=payload.idempotency_key, payload_hash=fingerprint,
                       created_by_user_id=reader.user.id, created_by_name=reader.user.full_name,
                       store_name=reader.store.name, business_date=today, subtotal=total, total=total,
                       cash_tendered=payload.cash_tendered, cash_change=payload.cash_tendered - total,
                       receipt_snapshot={})
        session.add(sale)
        session.flush()
        for position, line in enumerate(lines, 1):
            item = PosSaleItem(store_id=reader.store.id, sale_id=sale.id, position=position,
                               **{key: line[key] for key in ("product_id", "product_name", "sku", "barcode", "unit")},
                               quantity=Decimal(line["quantity"]), unit_price=Decimal(line["unit_price"]),
                               line_total=Decimal(line["line_total"]))
            session.add(item)
            session.flush()
            for batch, quantity in plans[item.product_id]:
                allocation = PosSaleBatchAllocation(store_id=reader.store.id, sale_item_id=item.id,
                                                    product_id=item.product_id, batch_id=batch.id,
                                                    batch_number=batch.batch_number, expiry_date=batch.expiry_date,
                                                    quantity=quantity)
                session.add(allocation)
                session.flush()
                batch.remaining_quantity -= quantity
                session.add(StockMovement(store_id=reader.store.id, product_id=item.product_id, batch_id=batch.id,
                                          movement_type="SALE", quantity_change=-quantity,
                                          reference_type="POS_SALE", reference_id=str(sale.id),
                                          created_by_user_id=reader.user.id, pos_sale_allocation_id=allocation.id))
        session.flush()
        session.refresh(sale)
        result = _receipt(session, sale, lock=True)
        sale.receipt_snapshot = result
        session.flush()
        return result, False

    return _transaction(session, context, post)


def get_sale(session, context, sale_id):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    return _receipt(session, _sale(session, reader, sale_id))


def recover_sale(session, context, idempotency_key):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    query = select(PosSale).where(PosSale.store_id == reader.store.id, PosSale.idempotency_key == idempotency_key)
    if reader.role == Role.CASHIER:
        query = query.where(PosSale.created_by_user_id == reader.user.id)
    sale = session.scalar(query)
    if sale is None:
        _fail("Sale not found.", "NOT_FOUND", 404)
    return _receipt(session, sale)


def _date_range(store, date_from, date_to, *, bounded=False):
    today = inventory.local_date(store)
    if bounded:
        date_from, date_to = date_from or date_to or today, date_to or today
    for value in (date_from, date_to):
        if value is not None and (value > today or value.year < 1900):
            _fail("Dates must be valid observed store-local dates from 1900 through today.", "INVALID_DATE_RANGE")
    if date_from and date_to and (date_from > date_to or (bounded and (date_to - date_from).days > 365)):
        _fail("Choose an ordered date range of at most 366 days.", "INVALID_DATE_RANGE")
    return date_from, date_to


def _page(session, query, page, page_size, serialize):
    if not 1 <= page <= 1_000_000 or not 1 <= page_size <= 100:
        _fail("Invalid pagination.", "INVALID_PAGINATION")
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = session.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [serialize(row) for row in rows], "page": page, "page_size": page_size,
            "total": total, "total_pages": (total + page_size - 1) // page_size}


def list_sales(session, context, *, page=1, page_size=20, search="", date_from=None, date_to=None,
               sort_by="created_at", sort_order="desc"):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    date_from, date_to = _date_range(reader.store, date_from, date_to)
    query = select(PosSale).where(PosSale.store_id == reader.store.id)
    if reader.role == Role.CASHIER:
        query = query.where(PosSale.created_by_user_id == reader.user.id)
    if date_from:
        query = query.where(PosSale.business_date >= date_from)
    if date_to:
        query = query.where(PosSale.business_date <= date_to)
    if search:
        query = query.where(or_(PosSale.receipt_number.contains(search, autoescape=True), PosSale.idempotency_key.contains(search, autoescape=True)))
    fields = {name: getattr(PosSale, name) for name in ("created_at", "business_date", "receipt_number", "total")}
    if sort_by not in fields or sort_order not in {"asc", "desc"}:
        _fail("Choose a supported sale sort field and order.", "INVALID_SORT")
    column = fields[sort_by]
    order = column.desc() if sort_order == "desc" else column.asc()
    return _page(session, query.order_by(order, PosSale.id.desc()), page, page_size, lambda row: _receipt(session, row))


def catalog_search(session, context, *, query="", exact=False, page=1, page_size=20):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    if query.strip() and any(not character.isprintable() for character in query):
        _fail("Enter printable search text.", "INVALID_SCAN")
    try:
        text = _text(query)
    except ValueError:
        _fail("Enter printable search text.", "INVALID_SCAN")
    if len(text) > (100 if exact else 200):
        _fail("Search text exceeds the supported length.", "INVALID_SCAN")
    statement = select(Product).where(Product.store_id == reader.store.id, Product.is_active.is_(True))
    if exact:
        if not text:
            return {"items": [], "page": page, "page_size": page_size, "total": 0, "total_pages": 0}
        statement = statement.where(or_(Product.barcode == text, Product.sku == text.upper()))
        count = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
        if count > 1:
            _fail("The scan matches more than one product. Choose a product explicitly.", "AMBIGUOUS_SCAN", 409)
    elif text:
        statement = statement.where(or_(*[column.contains(text, autoescape=True) for column in (Product.name, Product.sku, Product.barcode)]))

    def result(product):
        stock = inventory.get_product_stock(session, reader, product.id)
        return {"id": product.id, "name": product.name, "sku": product.sku, "barcode": product.barcode,
                "unit": product.unit, "selling_price": _money(product.selling_price),
                "inventory_initialized": stock.inventory_initialized, "sellable_stock": stock.sellable_stock,
                "stock_status": stock.status}

    return _page(session, statement.order_by(Product.name, Product.id), page, page_size, result)


def create_return(session, context, sale_id, payload):
    normalized = payload.model_dump(mode="json", exclude={"idempotency_key"})
    normalized["items"] = sorted(normalized["items"], key=lambda item: item["sale_item_id"])
    fingerprint = _fingerprint(normalized | {"sale_id": sale_id})

    def post(reader):
        sale = _sale(session, reader, sale_id, lock=True)
        existing = session.scalar(_current(select(PosReturn).where(
            PosReturn.store_id == reader.store.id, PosReturn.idempotency_key == payload.idempotency_key,
        ), True))
        if existing is not None:
            if existing.payload_hash != fingerprint:
                _fail("This return key was already used with a different request.", "IDEMPOTENCY_CONFLICT", 409)
            return _return_response(session, existing, lock=True), True

        original_items = {item.id: item for item in _rows(session, PosSaleItem, reader.store.id, lock=True, sale_id=sale.id)}
        requested = {item.sale_item_id: item for item in payload.items}
        if not set(requested) <= set(original_items):
            _fail("Original sale item not found.", "NOT_FOUND", 404)
        products = {}
        for product_id in sorted({original_items[item_id].product_id for item_id in requested}):
            product = session.scalar(_current(select(Product).where(
                Product.id == product_id, Product.store_id == reader.store.id,
            ), True))
            if product is None:
                _fail("Original product not found.", "NOT_FOUND", 404)
            products[product_id] = product
        today = inventory.local_date(reader.store)
        plans, refunds = {}, {}
        # Lock all original physical batches in product/FEFO order, not return
        # selection order. Store serialization matches every Phase 4 writer.
        batch_ids = set()
        originals_by_item = {}
        for item_id in sorted(requested):
            allocations = _rows(session, PosSaleBatchAllocation, reader.store.id, lock=True, sale_item_id=item_id)
            originals_by_item[item_id] = allocations
            batch_ids.update(allocation.batch_id for allocation in allocations)
        batch_query = select(InventoryBatch).where(
            InventoryBatch.store_id == reader.store.id, InventoryBatch.id.in_(batch_ids),
        ).order_by(InventoryBatch.product_id, InventoryBatch.expiry_date.is_(None), InventoryBatch.expiry_date, InventoryBatch.id)
        batches = {batch.id: batch for batch in session.scalars(_current(batch_query, True))}

        for item_id in sorted(requested):
            line, original = requested[item_id], original_items[item_id]
            previous = _rows(session, PosReturnItem, reader.store.id, lock=True, sale_item_id=item_id)
            previous_qty = sum((item.quantity for item in previous), ZERO)
            previous_refund = sum((item.refund_amount for item in previous), Decimal("0.00"))
            cumulative = previous_qty + line.quantity
            if cumulative > original.quantity:
                _fail("The cumulative return quantity exceeds the original sale.", "RETURN_EXCEEDS_SALE", 409)
            # Cumulative rounding pays the exact final cent, even after many
            # tiny partial returns; independently rounded partials cannot do so.
            cumulative_refund = (original.line_total * cumulative / original.quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            refund = cumulative_refund - previous_refund
            if refund < 0 or cumulative_refund > original.line_total:
                _fail("The refund would exceed the original line value.", "REFUND_EXCEEDS_SALE", 409)
            refunds[item_id] = refund
            if line.restock and not products[original.product_id].is_active:
                _fail("Inactive products cannot reenter sellable inventory.", "RETURN_NOT_SELLABLE")
            needed, plan = line.quantity, []
            for allocation in originals_by_item[item_id]:
                consumed = sum((row.quantity for row in _rows(
                    session, PosReturnAllocation, reader.store.id, lock=True, sale_allocation_id=allocation.id,
                )), ZERO)
                available = allocation.quantity - consumed
                if available < 0:
                    _fail("Original allocation evidence is inconsistent; manual review is required.", "RETURN_LINEAGE_CONFLICT", 409)
                take = min(needed, available)
                if take == 0:
                    continue
                batch = batches.get(allocation.batch_id)
                if batch is None:
                    _fail("The original physical batch is unavailable; restocking is refused.", "RETURN_BATCH_UNAVAILABLE", 409)
                if line.restock:
                    if batch.expiry_date is not None and batch.expiry_date < today:
                        _fail("An expired original batch cannot receive a sellable return.", "RETURN_NOT_SELLABLE")
                    if batch.remaining_quantity + take > batch.received_quantity:
                        _fail("The original batch has insufficient return headroom; reconcile it first.", "RETURN_BATCH_CAPACITY", 409)
                plan.append((allocation, batch, take))
                needed -= take
                if needed == 0:
                    break
            if needed != 0:
                _fail("The return exceeds the unreturned original allocations.", "RETURN_EXCEEDS_SALE", 409)
            plans[item_id] = plan

        document = PosReturn(store_id=reader.store.id, sale_id=sale.id,
                             idempotency_key=payload.idempotency_key, payload_hash=fingerprint,
                             created_by_user_id=reader.user.id, created_by_name=reader.user.full_name,
                             reason=payload.reason, business_date=today,
                             refund_amount=sum(refunds.values(), Decimal("0.00")))
        session.add(document)
        session.flush()
        for item_id in sorted(requested):
            line, original = requested[item_id], original_items[item_id]
            item = PosReturnItem(store_id=reader.store.id, return_id=document.id, sale_id=sale.id,
                                 sale_item_id=original.id, product_id=original.product_id,
                                 quantity=line.quantity, refund_amount=refunds[item_id],
                                 restock=line.restock, item_condition=line.condition)
            session.add(item)
            session.flush()
            for original_allocation, batch, quantity in plans[item_id]:
                allocation = PosReturnAllocation(store_id=reader.store.id, return_item_id=item.id,
                                                 sale_item_id=original.id,
                                                 sale_allocation_id=original_allocation.id,
                                                 product_id=original.product_id, batch_id=batch.id,
                                                 quantity=quantity, restocked=line.restock)
                session.add(allocation)
                session.flush()
                if line.restock:
                    batch.remaining_quantity += quantity
                    session.add(StockMovement(store_id=reader.store.id, product_id=original.product_id,
                                              batch_id=batch.id, movement_type="RETURN", quantity_change=quantity,
                                              reference_type="POS_RETURN", reference_id=str(document.id),
                                              created_by_user_id=reader.user.id, pos_return_allocation_id=allocation.id))
        session.flush()
        session.refresh(document)
        return _return_response(session, document, lock=True), False

    return _transaction(session, context, post, admin=True)


def list_returns(session, context, sale_id):
    reader = assert_role(session, context, Role.ADMIN, Role.CASHIER)
    sale = _sale(session, reader, sale_id)
    return {"items": [_return_response(session, row) for row in _rows(session, PosReturn, reader.store.id, sale_id=sale.id)]}


def summary(session, context, *, date_from=None, date_to=None):
    reader = assert_role(session, context, Role.ADMIN)
    date_from, date_to = _date_range(reader.store, date_from, date_to, bounded=True)
    sale_days = session.execute(select(PosSale.business_date, func.count(PosSale.id)).where(
        PosSale.store_id == reader.store.id, PosSale.business_date.between(date_from, date_to),
    ).group_by(PosSale.business_date)).all()
    return_days = session.execute(select(PosReturn.business_date).where(
        PosReturn.store_id == reader.store.id, PosReturn.business_date.between(date_from, date_to),
    ).group_by(PosReturn.business_date)).scalars().all()
    # SQL aggregations keep the number of rows bounded by observed day/product,
    # rather than loading every transaction or synthesizing absent date rows.
    sale_aggregate = session.execute(select(
        PosSale.business_date, PosSaleItem.product_id, PosSaleItem.product_name, PosSaleItem.sku,
        func.sum(PosSaleItem.quantity), func.sum(PosSaleItem.line_total),
    ).join(PosSaleItem, (PosSaleItem.sale_id == PosSale.id) & (PosSaleItem.store_id == PosSale.store_id)).where(
        PosSale.store_id == reader.store.id, PosSale.business_date.between(date_from, date_to),
    ).group_by(PosSale.business_date, PosSaleItem.product_id, PosSaleItem.product_name, PosSaleItem.sku)).all()
    return_aggregate = session.execute(select(
        PosReturn.business_date, PosReturnItem.product_id, PosSaleItem.product_name, PosSaleItem.sku,
        func.sum(PosReturnItem.quantity), func.sum(PosReturnItem.refund_amount),
    ).join(PosReturnItem, (PosReturnItem.return_id == PosReturn.id) & (PosReturnItem.store_id == PosReturn.store_id)).join(
        PosSaleItem, (PosSaleItem.id == PosReturnItem.sale_item_id) & (PosSaleItem.store_id == PosReturnItem.store_id),
    ).where(
        PosReturn.store_id == reader.store.id, PosReturn.business_date.between(date_from, date_to),
    ).group_by(PosReturn.business_date, PosReturnItem.product_id, PosSaleItem.product_name, PosSaleItem.sku)).all()

    def empty():
        return {"sale_count": 0, "sold_units": ZERO, "returned_units": ZERO,
                "gross_sales": Decimal("0.00"), "refund_amount": Decimal("0.00")}

    days, products, product_days = {}, {}, {}
    for day, count in sale_days:
        days.setdefault(day, empty())["sale_count"] = int(count)
    for day in return_days:
        days.setdefault(day, empty())
    for is_return, rows in ((False, sale_aggregate), (True, return_aggregate)):
        for day, product_id, product_name, sku, units, amount in rows:
            product = products.setdefault(product_id, empty() | {"product_id": product_id, "product_name": product_name, "sku": sku})
            product_day = product_days.setdefault((day, product_id), empty() | {
                "business_date": day.isoformat(), "product_id": product_id, "product_name": product_name, "sku": sku,
            })
            for target in (days.setdefault(day, empty()), product, product_day):
                target["returned_units" if is_return else "sold_units"] += units
                target["refund_amount" if is_return else "gross_sales"] += amount

    def rendered(values, *, product=False):
        result = dict(values)
        result["net_units"] = _qty(result["sold_units"] - result["returned_units"])
        result["net_sales"] = _money(result["gross_sales"] - result["refund_amount"])
        for key in ("sold_units", "returned_units"):
            result[key] = _qty(result[key])
        for key in ("gross_sales", "refund_amount"):
            result[key] = _money(result[key])
        if product:
            result.pop("sale_count", None)
        return result

    totals = empty()
    for values in days.values():
        for key in totals:
            totals[key] += values[key]
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(),
            "timezone": str(inventory.store_zone(reader.store)), "source_kind": "POS_LIVE",
            **rendered(totals),
            "observed_days": [{"business_date": day.isoformat(), **rendered(values)} for day, values in sorted(days.items())],
            "products": [rendered(products[key], product=True) for key in sorted(products)],
            "product_days": [rendered(product_days[key], product=True) for key in sorted(product_days)],
            "warnings": SUMMARY_WARNINGS}
