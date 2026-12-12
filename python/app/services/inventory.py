"""Transactional physical batches and an append-only stock ledger.

Writes serialize per store, then lock affected products/batches. The store lock
also protects absent idempotency keys under MySQL REPEATABLE READ. Every retry
lookup is a current locking read rather than an earlier consistent snapshot.
"""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Category,
    InventoryBatch,
    Product,
    Role,
    StockAdjustment,
    StockMovement,
    StockReceipt,
    StockReceiptItem,
    Store,
    Supplier,
    User,
)
from app.models.common import utc_now
from app.schemas.catalog import PaginatedResponse, _quantity
from app.schemas.inventory import (
    AdjustmentCreate,
    AdjustmentResponse,
    BatchResponse,
    InventorySummary,
    MovementResponse,
    ReceiptCreate,
    ReceiptItemResponse,
    ReceiptResponse,
    ReconciliationItem,
    ReconciliationResponse,
    StockResponse,
)
from app.services.auth import AuthContext, assert_role

ZERO = Decimal("0.000")


class InventoryNotFound(ValueError):
    """Missing and foreign records deliberately share the same response."""


class InventoryConflict(ValueError):
    """An idempotency key or stock availability conflicts with this request."""


class InventoryInvalid(ValueError):
    """The request is incompatible with the current inventory state."""


def store_zone(store: Store) -> ZoneInfo:
    try:
        return ZoneInfo(store.timezone or "Asia/Karachi")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Asia/Karachi")


def local_date(store: Store, now: datetime | None = None) -> date:
    instant = now or utc_now()
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(store_zone(store)).date()


def _reader(session: Session, context: AuthContext) -> AuthContext:
    return assert_role(session, context, Role.ADMIN, Role.CASHIER)


def _record(session: Session, model, store_id: int, record_id: int, *, lock=False):
    statement = select(model).where(model.store_id == store_id, model.id == record_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(statement)
    if row is None:
        raise InventoryNotFound(f"{model.__name__} not found.")
    return row


def _product(session: Session, context: AuthContext, product_id: int, *, lock=False) -> Product:
    row = _record(session, Product, context.store.id, product_id, lock=lock)
    if context.role == Role.CASHIER and not row.is_active:
        raise InventoryNotFound("Product not found.")
    return row


def _lock_store(session: Session, store_id: int):
    session.scalar(select(Store.id).where(Store.id == store_id).with_for_update())


def _payload_hash(payload) -> str:
    data = payload.model_dump(mode="json", exclude={"idempotency_key"})
    if "items" in data:
        data["items"] = sorted(data["items"], key=lambda item: json.dumps(item, sort_keys=True))
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _existing(session: Session, model, store_id: int, key: str, fingerprint: str):
    row = session.scalar(select(model).where(
        model.store_id == store_id, model.idempotency_key == key,
    ).with_for_update().execution_options(populate_existing=True))
    if row is not None and row.payload_hash != fingerprint:
        raise InventoryConflict("This idempotency key was already used with a different request.")
    return row


def _qty(value) -> str:
    return format(Decimal(value or 0), ".3f")


def _money(value) -> str:
    return format(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ".2f")


def _receipt_response(session: Session, receipt: StockReceipt, *, current_read=False) -> ReceiptResponse:
    item_query = select(StockReceiptItem).where(
        StockReceiptItem.store_id == receipt.store_id,
        StockReceiptItem.receipt_id == receipt.id,
    ).order_by(StockReceiptItem.id)
    movement_query = select(StockMovement.batch_id, StockMovement.id).where(
        StockMovement.store_id == receipt.store_id,
        StockMovement.reference_type == "STOCK_RECEIPT",
        StockMovement.reference_id == str(receipt.id),
    )
    if current_read:
        # Authentication may already have established an older MySQL snapshot.
        # Replay must see the winner's committed child rows as well as its key.
        item_query = item_query.with_for_update().execution_options(populate_existing=True)
        movement_query = movement_query.with_for_update()
    items = session.scalars(item_query).all()
    movements = session.execute(movement_query).all()
    movement_ids = dict(movements)
    total = Decimal("0.00")
    lines = []
    for item in items:
        amount = (item.quantity_received * item.purchase_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total += amount
        lines.append(ReceiptItemResponse(
            id=item.id, product_id=item.product_id, product_name=item.product_name,
            sku=item.sku, batch_id=item.batch_id, batch_number=item.batch_number,
            expiry_date=item.expiry_date, quantity_received=_qty(item.quantity_received),
            purchase_cost=_money(item.purchase_cost), line_total=_money(amount),
            movement_id=movement_ids[item.batch_id],
        ))
    return ReceiptResponse(
        id=receipt.id, store_id=receipt.store_id, supplier_id=receipt.supplier_id,
        supplier_name=receipt.supplier_name, supplier_invoice_number=receipt.supplier_invoice_number,
        idempotency_key=receipt.idempotency_key, received_at=receipt.received_at,
        created_at=receipt.created_at, created_by_user_id=receipt.created_by_user_id,
        created_by_name=receipt.created_by_name, total_cost=_money(total), items=lines,
    )


def create_receipt(session: Session, context: AuthContext, payload: ReceiptCreate) -> ReceiptResponse:
    admin = assert_role(session, context, Role.ADMIN)
    store_id, user_id, actor = admin.store.id, admin.user.id, admin.user.full_name
    fingerprint = _payload_hash(payload)
    try:
        _lock_store(session, store_id)
        receipt = _existing(session, StockReceipt, store_id, payload.idempotency_key, fingerprint)
        if receipt is not None:
            result = _receipt_response(session, receipt, current_read=True)
            session.commit()
            return result
        supplier = _record(session, Supplier, store_id, payload.supplier_id, lock=True)
        if not supplier.is_active:
            raise InventoryInvalid("Choose an active supplier for receiving.")
        products = {}
        for product_id in sorted({item.product_id for item in payload.items}):
            product = _product(session, admin, product_id, lock=True)
            if not product.is_active:
                raise InventoryInvalid("New receipts require active products.")
            products[product_id] = product
        receipt = StockReceipt(
            store_id=store_id, supplier_id=supplier.id, supplier_name=supplier.name,
            supplier_invoice_number=payload.supplier_invoice_number,
            created_by_user_id=user_id, created_by_name=actor,
            idempotency_key=payload.idempotency_key, payload_hash=fingerprint,
        )
        session.add(receipt)
        session.flush()
        for index, item in enumerate(payload.items, start=1):
            product = products[item.product_id]
            number = item.batch_number or f"REC-{receipt.id}-{index}"
            batch = InventoryBatch(
                store_id=store_id, product_id=product.id, supplier_id=supplier.id,
                batch_number=number, received_quantity=item.quantity_received,
                remaining_quantity=item.quantity_received, expiry_date=item.expiry_date,
            )
            session.add(batch)
            session.flush()
            session.add(StockReceiptItem(
                store_id=store_id, receipt_id=receipt.id, product_id=product.id,
                product_name=product.name, sku=product.sku, batch_id=batch.id,
                batch_number=number, quantity_received=item.quantity_received,
                purchase_cost=item.purchase_cost, expiry_date=item.expiry_date,
            ))
            session.add(StockMovement(
                store_id=store_id, product_id=product.id, batch_id=batch.id,
                movement_type="RECEIPT", quantity_change=item.quantity_received,
                reference_type="STOCK_RECEIPT", reference_id=str(receipt.id),
                created_by_user_id=user_id,
            ))
        session.flush()
        session.refresh(receipt)
        result = _receipt_response(session, receipt)
        session.commit()
        return result
    except IntegrityError:
        session.rollback()
        raise InventoryConflict("The inventory document conflicts with an existing record.") from None
    except Exception:
        session.rollback()
        raise


def plan_batch_allocation(
    session: Session, context: AuthContext, product_id: int, quantity: Decimal,
    *, batch_id: int | None = None, expired_only=False, include_expired=False, lock=False,
) -> list[tuple[InventoryBatch, Decimal]]:
    """Return a read-only FEFO plan, expired excluded by default, null dates last.

    Future mutation callers must hold a transaction/product lock and use
    lock=True, then apply the plan and append ledger rows in that transaction.
    Manual damage/count corrections can opt into physical expired inventory.
    """
    reader = _reader(session, context)
    _product(session, reader, product_id)
    if not isinstance(quantity, Decimal) or not quantity.is_finite() or quantity <= 0:
        raise InventoryInvalid("Allocation quantity must be a positive Decimal.")
    try:
        quantity = _quantity(quantity)
    except ValueError:
        raise InventoryInvalid("Allocation quantity must fit the supported three-decimal quantity range.") from None
    conditions = [
        InventoryBatch.store_id == reader.store.id, InventoryBatch.product_id == product_id,
        InventoryBatch.remaining_quantity > 0,
    ]
    if batch_id is not None:
        batch = _record(session, InventoryBatch, reader.store.id, batch_id, lock=lock)
        if batch.product_id != product_id:
            raise InventoryNotFound("InventoryBatch not found.")
        conditions.append(InventoryBatch.id == batch_id)
    today = local_date(reader.store)
    if expired_only:
        conditions.append(InventoryBatch.expiry_date < today)
    elif not include_expired:
        conditions.append(or_(InventoryBatch.expiry_date.is_(None), InventoryBatch.expiry_date >= today))
    statement = select(InventoryBatch).where(*conditions).order_by(
        InventoryBatch.expiry_date.is_(None), InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc(),
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    rows = session.scalars(statement).all()
    needed, result = quantity, []
    for batch in rows:
        take = min(needed, batch.remaining_quantity)
        result.append((batch, take))
        needed -= take
        if needed == 0:
            return result
    raise InventoryConflict("Insufficient eligible physical stock for this operation.")


def _movement_statement(store_id: int):
    return select(
        StockMovement, Product.name.label("product_name"), Product.sku,
        InventoryBatch.batch_number, User.full_name.label("created_by_name"),
        StockAdjustment.reason, StockAdjustment.reference_note,
        StockAdjustment.product_name.label("adjustment_product_name"),
        StockAdjustment.sku.label("adjustment_sku"),
        StockAdjustment.created_by_name.label("adjustment_actor"),
        StockReceiptItem.product_name.label("receipt_product_name"),
        StockReceiptItem.sku.label("receipt_sku"),
        StockReceipt.created_by_name.label("receipt_actor"),
    ).join(Product, and_(Product.id == StockMovement.product_id, Product.store_id == StockMovement.store_id)).outerjoin(
        InventoryBatch, and_(InventoryBatch.id == StockMovement.batch_id, InventoryBatch.store_id == StockMovement.store_id),
    ).outerjoin(User, User.id == StockMovement.created_by_user_id).outerjoin(
        StockAdjustment, and_(StockMovement.reference_type == "STOCK_ADJUSTMENT", StockMovement.reference_id == cast(StockAdjustment.id, String), StockAdjustment.store_id == StockMovement.store_id),
    ).outerjoin(StockReceipt, and_(
        StockMovement.reference_type == "STOCK_RECEIPT", StockMovement.reference_id == cast(StockReceipt.id, String), StockReceipt.store_id == StockMovement.store_id,
    )).outerjoin(StockReceiptItem, and_(
        StockReceiptItem.receipt_id == StockReceipt.id, StockReceiptItem.batch_id == StockMovement.batch_id, StockReceiptItem.store_id == StockMovement.store_id,
    )).where(StockMovement.store_id == store_id)


def _movement_response(row) -> MovementResponse:
    movement = row[0]
    return MovementResponse(
        id=movement.id, store_id=movement.store_id, product_id=movement.product_id,
        product_name=row.adjustment_product_name or row.receipt_product_name or row.product_name,
        sku=row.adjustment_sku or row.receipt_sku or row.sku,
        batch_id=movement.batch_id, batch_number=row.batch_number,
        movement_type=movement.movement_type, quantity_change=_qty(movement.quantity_change),
        reference_type=movement.reference_type, reference_id=movement.reference_id,
        created_by_user_id=movement.created_by_user_id,
        created_by_name=row.adjustment_actor or row.receipt_actor or row.created_by_name,
        created_at=movement.created_at, reason=row.reason, reference_note=row.reference_note,
        pos_sale_allocation_id=movement.pos_sale_allocation_id,
        pos_return_allocation_id=movement.pos_return_allocation_id,
    )


def _adjustment_response(session: Session, adjustment: StockAdjustment, *, current_read=False) -> AdjustmentResponse:
    query = _movement_statement(adjustment.store_id).where(
        StockMovement.reference_type == "STOCK_ADJUSTMENT",
        StockMovement.reference_id == str(adjustment.id),
    ).order_by(StockMovement.id)
    if current_read:
        query = query.with_for_update().execution_options(populate_existing=True)
    rows = session.execute(query).all()
    fields = {name: getattr(adjustment, name) for name in (
        "id", "store_id", "product_id", "product_name", "sku", "idempotency_key",
        "movement_type", "reason", "batch_id", "batch_number", "expiry_date",
        "reference_note", "correction_of_movement_id", "created_by_user_id",
        "created_by_name", "created_at",
    )}
    return AdjustmentResponse(**fields, quantity_change=_qty(adjustment.quantity_change), movements=[_movement_response(row) for row in rows])


def create_adjustment(session: Session, context: AuthContext, payload: AdjustmentCreate) -> AdjustmentResponse:
    admin = assert_role(session, context, Role.ADMIN)
    store_id, user_id, actor = admin.store.id, admin.user.id, admin.user.full_name
    fingerprint = _payload_hash(payload)
    try:
        _lock_store(session, store_id)
        adjustment = _existing(session, StockAdjustment, store_id, payload.idempotency_key, fingerprint)
        if adjustment is not None:
            result = _adjustment_response(session, adjustment, current_read=True)
            session.commit()
            return result
        product = _product(session, admin, payload.product_id, lock=True)
        if payload.quantity_change > 0 and not product.is_active:
            raise InventoryInvalid("Positive adjustments require an active product.")
        if payload.batch_id is not None:
            # Validate ownership before inserting the FK-constrained document,
            # preserving the same 404 for missing and foreign batch identities.
            selected_batch = _record(session, InventoryBatch, store_id, payload.batch_id, lock=True)
            if selected_batch.product_id != product.id:
                raise InventoryNotFound("InventoryBatch not found.")
        resolved_expiry = payload.expiry_date
        if payload.correction_of_movement_id is not None:
            original = _record(session, StockMovement, store_id, payload.correction_of_movement_id, lock=True)
            if original.movement_type in {"SALE", "RETURN"}:
                raise InventoryInvalid("POS sale and return movements require the audited POS return workflow; they cannot be directly compensated.")
            if original.product_id != product.id:
                raise InventoryNotFound("StockMovement not found.")
            if payload.quantity_change != -original.quantity_change:
                raise InventoryInvalid("A compensating adjustment must exactly reverse the referenced movement quantity.")
            if session.scalar(select(StockAdjustment.id).where(
                StockAdjustment.store_id == store_id,
                StockAdjustment.correction_of_movement_id == original.id,
            ).with_for_update()) is not None:
                raise InventoryConflict("This movement already has a compensating adjustment.")
            if payload.quantity_change < 0 and payload.batch_id != original.batch_id:
                raise InventoryInvalid("Deduction compensation must select the original movement batch.")
            if payload.quantity_change > 0 and original.batch_id is not None:
                original_batch = _record(session, InventoryBatch, store_id, original.batch_id, lock=True)
                if payload.expiry_date is not None and payload.expiry_date != original_batch.expiry_date:
                    raise InventoryInvalid("Compensation must preserve the original batch expiry date.")
                resolved_expiry = original_batch.expiry_date
        adjustment = StockAdjustment(
            store_id=store_id, product_id=product.id, product_name=product.name, sku=product.sku,
            movement_type=payload.movement_type, quantity_change=payload.quantity_change,
            reason=payload.reason, reference_note=payload.reference_note, batch_id=payload.batch_id,
            batch_number=payload.batch_number, expiry_date=resolved_expiry,
            correction_of_movement_id=payload.correction_of_movement_id,
            created_by_user_id=user_id, created_by_name=actor,
            idempotency_key=payload.idempotency_key, payload_hash=fingerprint,
        )
        session.add(adjustment)
        session.flush()
        if payload.quantity_change > 0:
            batch = InventoryBatch(
                store_id=store_id, product_id=product.id, supplier_id=None,
                batch_number=payload.batch_number or f"ADJ-{adjustment.id}",
                received_quantity=payload.quantity_change, remaining_quantity=payload.quantity_change,
                expiry_date=resolved_expiry,
            )
            session.add(batch)
            session.flush()
            adjustment.batch_id, adjustment.batch_number = batch.id, batch.batch_number
            allocations = [(batch, payload.quantity_change)]
        else:
            allocations = plan_batch_allocation(
                session, admin, product.id, -payload.quantity_change,
                batch_id=payload.batch_id, expired_only=payload.movement_type == "EXPIRY_DISPOSAL",
                include_expired=True, lock=True,
            )
            for batch, quantity in allocations:
                batch.remaining_quantity -= quantity
            if payload.batch_id is not None:
                adjustment.batch_number = allocations[0][0].batch_number
                adjustment.expiry_date = allocations[0][0].expiry_date
        for batch, quantity in allocations:
            session.add(StockMovement(
                store_id=store_id, product_id=product.id, batch_id=batch.id,
                movement_type=payload.movement_type,
                quantity_change=quantity if payload.quantity_change > 0 else -quantity,
                reference_type="STOCK_ADJUSTMENT", reference_id=str(adjustment.id),
                created_by_user_id=user_id,
            ))
        session.flush()
        # Refresh persisted second-resolution timestamps for byte-stable replay.
        session.refresh(adjustment)
        for row in session.scalars(select(StockMovement).where(
            StockMovement.store_id == store_id, StockMovement.reference_type == "STOCK_ADJUSTMENT",
            StockMovement.reference_id == str(adjustment.id),
        )).all():
            session.refresh(row)
        result = _adjustment_response(session, adjustment)
        session.commit()
        return result
    except IntegrityError:
        session.rollback()
        raise InventoryConflict("The inventory document conflicts with an existing record.") from None
    except Exception:
        session.rollback()
        raise


def _ordering(fields: dict, sort_by: str, sort_order: str):
    if sort_by not in fields or sort_order not in {"asc", "desc"}:
        raise InventoryInvalid("Unsupported sort field or direction.")
    return fields[sort_by].desc() if sort_order == "desc" else fields[sort_by].asc()


def _paginate(session, statement, *, page, page_size, order, tie_breaker, serialize):
    total = int(session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0)
    rows = session.execute(statement.order_by(order, tie_breaker).offset((page - 1) * page_size).limit(page_size)).all()
    return PaginatedResponse(
        items=[serialize(row) for row in rows], page=page, page_size=page_size,
        total=total, total_pages=(total + page_size - 1) // page_size,
    )


def _stock_statement(store_id: int, today: date):
    totals = select(
        InventoryBatch.product_id,
        func.sum(InventoryBatch.remaining_quantity).label("on_hand"),
        func.sum(case((InventoryBatch.expiry_date < today, InventoryBatch.remaining_quantity), else_=0)).label("expired"),
        func.count().label("batch_count"),
    ).where(InventoryBatch.store_id == store_id).group_by(InventoryBatch.product_id).subquery()
    on_hand = func.coalesce(totals.c.on_hand, 0)
    expired = func.coalesce(totals.c.expired, 0)
    sellable = on_hand - expired
    count = func.coalesce(totals.c.batch_count, 0)
    status = case(
        (count == 0, "NOT_INITIALIZED"), (sellable == 0, "OUT_OF_STOCK"),
        (sellable <= Product.minimum_stock, "LOW_STOCK"), else_="IN_STOCK",
    )
    return select(
        Product.id.label("product_id"), Product.name.label("product_name"), Product.sku,
        Product.category_id, Category.name.label("category_name"), Product.unit,
        Product.is_active, Product.minimum_stock,
        on_hand.label("on_hand_stock"), expired.label("expired_stock"),
        sellable.label("sellable_stock"), count.label("batch_count"),
        (count > 0).label("inventory_initialized"), status.label("status"),
        (sellable <= Product.minimum_stock).label("is_low_stock"),
        (sellable == 0).label("is_out_of_stock"),
    ).join(Category, and_(Category.id == Product.category_id, Category.store_id == Product.store_id)).outerjoin(
        totals, totals.c.product_id == Product.id,
    ).where(Product.store_id == store_id)


def _stock_response(row) -> StockResponse:
    fields = dict(row._mapping)
    for field in ("minimum_stock", "on_hand_stock", "expired_stock", "sellable_stock"):
        fields[field] = _qty(fields[field])
    return StockResponse(**fields)


def list_stock(
    session: Session, context: AuthContext, *, page=1, page_size=20, search="",
    category_id=None, product_id=None, product_ids=None, is_active=None, status=None,
    sort_by="product_name", sort_order="asc", alert=None,
) -> PaginatedResponse[StockResponse]:
    reader = _reader(session, context)
    statement = _stock_statement(reader.store.id, local_date(reader.store))
    if reader.role == Role.CASHIER:
        statement = statement.where(Product.is_active.is_(True))
    elif is_active is not None:
        statement = statement.where(Product.is_active.is_(is_active))
    if category_id is not None:
        statement = statement.where(Product.category_id == category_id)
    if product_id is not None:
        statement = statement.where(Product.id == product_id)
    if product_ids is not None:
        statement = statement.where(Product.id.in_(product_ids))
    if search:
        statement = statement.where(or_(*[column.contains(search, autoescape=True) for column in (Product.name, Product.sku, Product.barcode)]))
    # Filter aggregate expressions through a subquery, avoiding N+1 queries.
    source = statement.subquery()
    query = select(source)
    if status is not None:
        query = query.where(source.c.status == status)
    if alert == "low_stock":
        query = query.where(source.c.is_low_stock.is_(True))
    elif alert == "out_of_stock":
        query = query.where(source.c.is_out_of_stock.is_(True))
    fields = {key: source.c[key] for key in (
        "product_name", "sku", "category_name", "on_hand_stock", "sellable_stock",
        "expired_stock", "minimum_stock", "status",
    )}
    return _paginate(session, query, page=page, page_size=page_size,
                     order=_ordering(fields, sort_by, sort_order), tie_breaker=source.c.product_id.asc(), serialize=_stock_response)


def get_product_stock(session: Session, context: AuthContext, product_id: int) -> StockResponse:
    reader = _reader(session, context)
    _product(session, reader, product_id)
    return list_stock(session, reader, product_id=product_id).items[0]


def _expiry_status(expiry: date | None, today: date) -> str:
    if expiry is None:
        return "NO_EXPIRY"
    days = (expiry - today).days
    if days < 0:
        return "EXPIRED"
    if days <= 3:
        return "EXPIRING_3_DAYS"
    if days <= 7:
        return "EXPIRING_7_DAYS"
    if days <= 30:
        return "EXPIRING_30_DAYS"
    return "FRESH"


def list_batches(
    session: Session, context: AuthContext, *, page=1, page_size=20, search="",
    product_id=None, supplier_id=None, expiry_status=None, has_remaining=False,
    sort_by="created_at", sort_order="desc", alert=None, product_scoped=False,
) -> PaginatedResponse[BatchResponse]:
    reader = _reader(session, context) if product_scoped else assert_role(session, context, Role.ADMIN)
    if product_scoped:
        _product(session, reader, product_id)
    today = local_date(reader.store)
    statement = select(
        InventoryBatch, Product.name.label("product_name"), Product.sku,
        Supplier.name.label("supplier_name"),
    ).join(Product, and_(Product.id == InventoryBatch.product_id, Product.store_id == InventoryBatch.store_id)).outerjoin(
        Supplier, and_(Supplier.id == InventoryBatch.supplier_id, Supplier.store_id == InventoryBatch.store_id),
    ).where(InventoryBatch.store_id == reader.store.id)
    if product_id is not None:
        statement = statement.where(InventoryBatch.product_id == product_id)
    if supplier_id is not None:
        statement = statement.where(InventoryBatch.supplier_id == supplier_id)
    if has_remaining or alert is not None:
        statement = statement.where(InventoryBatch.remaining_quantity > 0)
    if reader.role == Role.CASHIER:
        statement = statement.where(Product.is_active.is_(True))
    if search:
        statement = statement.where(or_(*[column.contains(search, autoescape=True) for column in (Product.name, Product.sku, InventoryBatch.batch_number)]))
    expiry = InventoryBatch.expiry_date
    buckets = {
        "EXPIRED": expiry < today, "NO_EXPIRY": expiry.is_(None),
        "EXPIRING_3_DAYS": expiry.between(today, today + timedelta(days=3)),
        "EXPIRING_7_DAYS": expiry.between(today + timedelta(days=4), today + timedelta(days=7)),
        "EXPIRING_30_DAYS": expiry.between(today + timedelta(days=8), today + timedelta(days=30)),
        "FRESH": expiry > today + timedelta(days=30),
    }
    if expiry_status is not None:
        if expiry_status not in buckets:
            raise InventoryInvalid("Unsupported expiry status.")
        statement = statement.where(buckets[expiry_status])
    if alert == "expired":
        statement = statement.where(expiry < today)
    elif alert == "no_expiry":
        statement = statement.where(expiry.is_(None))
    elif alert in {"expiring_3", "expiring_7", "expiring_30"}:
        statement = statement.where(expiry.between(today, today + timedelta(days=int(alert.split("_")[1]))))
    fields = {
        "created_at": InventoryBatch.created_at, "expiry_date": expiry,
        "product_name": Product.name, "remaining_quantity": InventoryBatch.remaining_quantity,
        "batch_number": InventoryBatch.batch_number,
    }

    def serialize(row):
        batch = row[0]
        return BatchResponse(
            id=batch.id, store_id=batch.store_id, product_id=batch.product_id,
            product_name=row.product_name, sku=row.sku,
            supplier_id=batch.supplier_id if reader.role == Role.ADMIN else None,
            supplier_name=row.supplier_name if reader.role == Role.ADMIN else None,
            batch_number=batch.batch_number, received_quantity=_qty(batch.received_quantity),
            remaining_quantity=_qty(batch.remaining_quantity), expiry_date=batch.expiry_date,
            days_remaining=(batch.expiry_date - today).days if batch.expiry_date else None,
            expiry_status=_expiry_status(batch.expiry_date, today), created_at=batch.created_at,
        )

    return _paginate(session, statement, page=page, page_size=page_size,
                     order=_ordering(fields, sort_by, sort_order), tie_breaker=InventoryBatch.id.asc(), serialize=serialize)


def _date_conditions(column, store, date_from, date_to):
    if date_from and date_to and date_from > date_to:
        raise InventoryInvalid("The start date must not follow the end date.")
    conditions = []
    zone = store_zone(store)
    if date_from:
        try:
            start = datetime.combine(date_from, time.min, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
        except (OverflowError, ValueError):
            raise InventoryInvalid("The start date exceeds the supported calendar range.") from None
        conditions.append(column >= start)
    if date_to:
        # Use an exclusive next-midnight bound rather than losing microseconds.
        try:
            next_date = date_to + timedelta(days=1)
            end = datetime.combine(next_date, time.min, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
        except (OverflowError, ValueError):
            raise InventoryInvalid("The end date exceeds the supported calendar range.") from None
        conditions.append(column < end)
    return conditions


def list_receipts(
    session: Session, context: AuthContext, *, page=1, page_size=20, search="",
    supplier_id=None, date_from=None, date_to=None, sort_by="received_at", sort_order="desc",
) -> PaginatedResponse[ReceiptResponse]:
    admin = assert_role(session, context, Role.ADMIN)
    statement = select(StockReceipt).where(
        StockReceipt.store_id == admin.store.id,
        *_date_conditions(StockReceipt.received_at, admin.store, date_from, date_to),
    )
    if supplier_id is not None:
        statement = statement.where(StockReceipt.supplier_id == supplier_id)
    if search:
        statement = statement.where(or_(*[column.contains(search, autoescape=True) for column in (StockReceipt.supplier_name, StockReceipt.supplier_invoice_number)]))
    fields = {name: getattr(StockReceipt, name) for name in ("received_at", "created_at", "supplier_invoice_number")}
    return _paginate(session, statement, page=page, page_size=page_size,
                     order=_ordering(fields, sort_by, sort_order), tie_breaker=StockReceipt.id.asc(), serialize=lambda row: _receipt_response(session, row[0]))


def get_receipt(session: Session, context: AuthContext, receipt_id: int) -> ReceiptResponse:
    admin = assert_role(session, context, Role.ADMIN)
    return _receipt_response(session, _record(session, StockReceipt, admin.store.id, receipt_id))


def list_movements(
    session: Session, context: AuthContext, *, page=1, page_size=20, search="",
    product_id=None, batch_id=None, movement_type=None, created_by_user_id=None,
    date_from=None, date_to=None, sort_by="created_at", sort_order="desc",
) -> PaginatedResponse[MovementResponse]:
    admin = assert_role(session, context, Role.ADMIN)
    statement = _movement_statement(admin.store.id).where(*_date_conditions(StockMovement.created_at, admin.store, date_from, date_to))
    for column, value in (
        (StockMovement.product_id, product_id), (StockMovement.batch_id, batch_id),
        (StockMovement.movement_type, movement_type), (StockMovement.created_by_user_id, created_by_user_id),
    ):
        if value is not None:
            statement = statement.where(column == value)
    if search:
        statement = statement.where(or_(*[column.contains(search, autoescape=True) for column in (Product.name, Product.sku, InventoryBatch.batch_number, StockMovement.reference_id)]))
    fields = {
        "created_at": StockMovement.created_at, "quantity_change": StockMovement.quantity_change,
        "product_name": Product.name, "movement_type": StockMovement.movement_type,
    }
    return _paginate(session, statement, page=page, page_size=page_size,
                     order=_ordering(fields, sort_by, sort_order), tie_breaker=StockMovement.id.desc(), serialize=_movement_response)


def get_adjustment(session: Session, context: AuthContext, adjustment_id: int) -> AdjustmentResponse:
    admin = assert_role(session, context, Role.ADMIN)
    return _adjustment_response(session, _record(session, StockAdjustment, admin.store.id, adjustment_id))


def list_alerts(session: Session, context: AuthContext, *, kind="low_stock", page=1, page_size=20, search=""):
    admin = assert_role(session, context, Role.ADMIN)
    if kind in {"low_stock", "out_of_stock"}:
        return list_stock(session, admin, page=page, page_size=page_size, search=search, is_active=True, alert=kind)
    if kind in {"expired", "expiring_3", "expiring_7", "expiring_30", "no_expiry"}:
        return list_batches(session, admin, page=page, page_size=page_size, search=search, alert=kind, sort_by="expiry_date", sort_order="asc")
    raise InventoryInvalid("Unsupported inventory alert kind.")


def inventory_summary(session: Session, context: AuthContext) -> InventorySummary:
    admin = assert_role(session, context, Role.ADMIN)
    today = local_date(admin.store)
    physical = session.execute(select(
        func.coalesce(func.sum(InventoryBatch.remaining_quantity), 0),
        func.coalesce(func.sum(case((InventoryBatch.expiry_date < today, InventoryBatch.remaining_quantity), else_=0)), 0),
        func.coalesce(func.sum(case((and_(InventoryBatch.expiry_date.between(today, today + timedelta(days=30)), InventoryBatch.remaining_quantity > 0), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(InventoryBatch.expiry_date < today, InventoryBatch.remaining_quantity > 0), 1), else_=0)), 0),
    ).where(InventoryBatch.store_id == admin.store.id)).one()
    stocks = _stock_statement(admin.store.id, today).where(Product.is_active.is_(True)).subquery()
    low, out = session.execute(select(
        func.coalesce(func.sum(case((stocks.c.is_low_stock.is_(True), 1), else_=0)), 0),
        func.coalesce(func.sum(case((stocks.c.is_out_of_stock.is_(True), 1), else_=0)), 0),
    )).one()
    recent = session.scalar(select(func.coalesce(func.sum(StockReceiptItem.quantity_received), 0)).join(
        StockReceipt, and_(StockReceipt.id == StockReceiptItem.receipt_id, StockReceipt.store_id == StockReceiptItem.store_id),
    ).where(StockReceiptItem.store_id == admin.store.id, StockReceipt.received_at >= utc_now() - timedelta(days=7)))
    return InventorySummary(
        on_hand_units=_qty(physical[0]), expired_units=_qty(physical[1]),
        sellable_units=_qty(physical[0] - physical[1]), low_stock_products=int(low),
        out_of_stock_products=int(out), expiring_batches=int(physical[2]),
        expired_batches=int(physical[3]), recently_received_units=_qty(recent),
        store_date=today, timezone=str(store_zone(admin.store)),
    )


def reconcile_inventory(
    session: Session, context: AuthContext, *, page=1, page_size=20, discrepancies_only=True,
) -> ReconciliationResponse:
    """Report discrepancies without modifying any batch, document or ledger row."""
    admin = assert_role(session, context, Role.ADMIN)
    ledger = select(
        StockMovement.batch_id, func.sum(StockMovement.quantity_change).label("balance"),
    ).where(StockMovement.store_id == admin.store.id, StockMovement.batch_id.is_not(None)).group_by(StockMovement.batch_id).subquery()
    balance = func.coalesce(ledger.c.balance, 0)
    source = select(
        InventoryBatch.id.label("batch_id"), InventoryBatch.product_id,
        Product.name.label("product_name"), InventoryBatch.remaining_quantity,
        balance.label("movement_balance"),
        (InventoryBatch.remaining_quantity - balance).label("difference"),
    ).join(Product, and_(Product.id == InventoryBatch.product_id, Product.store_id == InventoryBatch.store_id)).outerjoin(
        ledger, ledger.c.batch_id == InventoryBatch.id,
    ).where(InventoryBatch.store_id == admin.store.id).subquery()
    checked = int(session.scalar(select(func.count()).select_from(source)) or 0)
    discrepancies = int(session.scalar(select(func.count()).select_from(source).where(source.c.difference != 0)) or 0)
    unbatched = int(session.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.store_id == admin.store.id, StockMovement.batch_id.is_(None),
    )) or 0)
    query = select(source)
    if discrepancies_only:
        query = query.where(source.c.difference != 0)

    def serialize(row):
        values = dict(row._mapping)
        values["consistent"] = values["difference"] == 0
        for name in ("remaining_quantity", "movement_balance", "difference"):
            values[name] = _qty(values[name])
        return ReconciliationItem(**values)

    result = _paginate(session, query, page=page, page_size=page_size,
                       order=source.c.batch_id.asc(), tie_breaker=source.c.product_id.asc(), serialize=serialize)
    return ReconciliationResponse(
        consistent=discrepancies == 0 and unbatched == 0, checked_batches=checked,
        discrepancy_count=discrepancies, unbatched_movement_count=unbatched,
        **result.model_dump(),
    )
