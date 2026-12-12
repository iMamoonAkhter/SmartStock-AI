"""Append-only cash POS documents and original-batch return lineage.

The ledger points to allocations, never the reverse, so there is no FK cycle.
Business ownership is enforced independently of route authorization.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin


class PosSale(CreatedAtMixin, Base):
    __tablename__ = "pos_sales"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_pos_sales_id_store"),
        UniqueConstraint("store_id", "receipt_number", name="uq_pos_sales_receipt"),
        UniqueConstraint("store_id", "idempotency_key", name="uq_pos_sales_key"),
        ForeignKeyConstraint(["store_id"], ["stores.id"], name="fk_pos_sales_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_pos_sales_actor_store", ondelete="RESTRICT"),
        CheckConstraint("status = 'COMPLETED' AND source_kind = 'POS_LIVE' AND payment_method = 'CASH' AND currency = 'PKR'", name="ck_pos_sales_policy"),
        CheckConstraint("subtotal >= 0 AND tax = 0 AND total = subtotal AND cash_tendered >= total AND cash_change = cash_tendered - total", name="ck_pos_sales_amounts"),
        Index("ix_pos_sales_store_day", "store_id", "business_date", "id"),
        Index("ix_pos_sales_actor_store", "created_by_user_id", "store_id", "id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    receipt_number: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    payload_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    created_by_name: Mapped[str] = mapped_column(String(150))
    store_name: Mapped[str] = mapped_column(String(150))
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED")
    source_kind: Mapped[str] = mapped_column(String(24), default="POS_LIVE")
    business_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="PKR")
    payment_method: Mapped[str] = mapped_column(String(16), default="CASH")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tax: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    cash_tendered: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    cash_change: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    receipt_snapshot: Mapped[dict] = mapped_column(JSON)


class PosSaleItem(Base):
    __tablename__ = "pos_sale_items"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "product_id", name="uq_pos_items_id_store_product"),
        UniqueConstraint("id", "store_id", "sale_id", "product_id", name="uq_pos_items_sale_identity"),
        UniqueConstraint("sale_id", "position", name="uq_pos_items_position"),
        UniqueConstraint("sale_id", "product_id", name="uq_pos_items_product"),
        ForeignKeyConstraint(["sale_id", "store_id"], ["pos_sales.id", "pos_sales.store_id"], name="fk_pos_items_sale_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_pos_items_product_store", ondelete="RESTRICT"),
        CheckConstraint("quantity > 0 AND unit_price >= 0 AND line_total >= 0 AND position > 0 AND line_total = ROUND(quantity * unit_price, 2)", name="ck_pos_items_values"),
        Index("ix_pos_items_product_store", "product_id", "store_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    sale_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer)
    product_name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str] = mapped_column(String(100))
    barcode: Mapped[str | None] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(32))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))


class PosSaleBatchAllocation(Base):
    __tablename__ = "pos_sale_batch_allocations"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "product_id", "batch_id", name="uq_pos_alloc_identity"),
        UniqueConstraint("id", "store_id", "product_id", "batch_id", "sale_item_id", name="uq_pos_alloc_return_identity"),
        UniqueConstraint("sale_item_id", "batch_id", name="uq_pos_alloc_item_batch"),
        ForeignKeyConstraint(["sale_item_id", "store_id", "product_id"], ["pos_sale_items.id", "pos_sale_items.store_id", "pos_sale_items.product_id"], name="fk_pos_alloc_item_store_product", ondelete="RESTRICT"),
        ForeignKeyConstraint(["batch_id", "store_id", "product_id"], ["inventory_batches.id", "inventory_batches.store_id", "inventory_batches.product_id"], name="fk_pos_alloc_batch_store_product", ondelete="RESTRICT"),
        CheckConstraint("quantity > 0", name="ck_pos_alloc_quantity"),
        Index("ix_pos_alloc_batch_store_product", "batch_id", "store_id", "product_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    sale_item_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    batch_id: Mapped[int] = mapped_column(Integer)
    batch_number: Mapped[str | None] = mapped_column(String(100))
    expiry_date: Mapped[date | None] = mapped_column(Date)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class PosReturn(CreatedAtMixin, Base):
    __tablename__ = "pos_returns"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "sale_id", name="uq_pos_returns_sale_identity"),
        UniqueConstraint("store_id", "idempotency_key", name="uq_pos_returns_key"),
        ForeignKeyConstraint(["sale_id", "store_id"], ["pos_sales.id", "pos_sales.store_id"], name="fk_pos_returns_sale_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_pos_returns_actor_store", ondelete="RESTRICT"),
        CheckConstraint("refund_amount >= 0 AND payment_method = 'CASH'", name="ck_pos_returns_cash"),
        Index("ix_pos_returns_store_day", "store_id", "business_date", "id"),
        Index("ix_pos_returns_actor_store", "created_by_user_id", "store_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    sale_id: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    payload_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    created_by_name: Mapped[str] = mapped_column(String(150))
    reason: Mapped[str] = mapped_column(String(1000))
    business_date: Mapped[date] = mapped_column(Date)
    refund_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    payment_method: Mapped[str] = mapped_column(String(16), default="CASH")


class PosReturnItem(Base):
    __tablename__ = "pos_return_items"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "product_id", "sale_item_id", name="uq_pos_return_items_identity"),
        UniqueConstraint("return_id", "sale_item_id", name="uq_pos_return_items_line"),
        ForeignKeyConstraint(["return_id", "store_id", "sale_id"], ["pos_returns.id", "pos_returns.store_id", "pos_returns.sale_id"], name="fk_pos_return_items_document", ondelete="RESTRICT"),
        ForeignKeyConstraint(["sale_item_id", "store_id", "sale_id", "product_id"], ["pos_sale_items.id", "pos_sale_items.store_id", "pos_sale_items.sale_id", "pos_sale_items.product_id"], name="fk_pos_return_items_original", ondelete="RESTRICT"),
        CheckConstraint("quantity > 0 AND refund_amount >= 0", name="ck_pos_return_items_values"),
        CheckConstraint("item_condition IN ('SELLABLE','DAMAGED','EXPIRED','OTHER') AND (restock = 0 OR item_condition = 'SELLABLE')", name="ck_pos_return_items_condition"),
        Index("ix_pos_return_items_original", "sale_item_id", "store_id", "sale_id", "product_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    return_id: Mapped[int] = mapped_column(Integer)
    sale_id: Mapped[int] = mapped_column(Integer)
    sale_item_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    refund_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    restock: Mapped[bool] = mapped_column(Boolean)
    item_condition: Mapped[str] = mapped_column(String(16))


class PosReturnAllocation(Base):
    __tablename__ = "pos_return_allocations"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "product_id", "batch_id", name="uq_pos_return_alloc_identity"),
        UniqueConstraint("return_item_id", "sale_allocation_id", name="uq_pos_return_alloc_original"),
        ForeignKeyConstraint(["return_item_id", "store_id", "product_id", "sale_item_id"], ["pos_return_items.id", "pos_return_items.store_id", "pos_return_items.product_id", "pos_return_items.sale_item_id"], name="fk_pos_return_alloc_item", ondelete="RESTRICT"),
        ForeignKeyConstraint(["sale_allocation_id", "store_id", "product_id", "batch_id", "sale_item_id"], ["pos_sale_batch_allocations.id", "pos_sale_batch_allocations.store_id", "pos_sale_batch_allocations.product_id", "pos_sale_batch_allocations.batch_id", "pos_sale_batch_allocations.sale_item_id"], name="fk_pos_return_alloc_original", ondelete="RESTRICT"),
        CheckConstraint("quantity > 0", name="ck_pos_return_alloc_quantity"),
        Index("ix_pos_return_alloc_original", "sale_allocation_id", "store_id", "product_id", "batch_id", "sale_item_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    return_item_id: Mapped[int] = mapped_column(Integer)
    sale_item_id: Mapped[int] = mapped_column(Integer)
    sale_allocation_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    batch_id: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    restocked: Mapped[bool] = mapped_column(Boolean)
