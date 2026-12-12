"""Immutable receiving and adjustment documents supplement the existing ledger."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin, utc_now


class StockReceipt(CreatedAtMixin, Base):
    __tablename__ = "stock_receipts"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_receipts_id_store"),
        UniqueConstraint("store_id", "idempotency_key", name="uq_receipts_store_key"),
        ForeignKeyConstraint(["supplier_id", "store_id"], ["suppliers.id", "suppliers.store_id"], name="fk_receipts_supplier_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_receipts_creator_store", ondelete="RESTRICT"),
        Index("ix_receipts_store_received", "store_id", "received_at"),
        Index("ix_receipts_supplier_store", "supplier_id", "store_id"),
        Index("ix_receipts_creator_store", "created_by_user_id", "store_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_receipts_store", ondelete="RESTRICT"))
    supplier_id: Mapped[int] = mapped_column(Integer)
    supplier_name: Mapped[str] = mapped_column(String(150))
    supplier_invoice_number: Mapped[str | None] = mapped_column(String(128))
    received_at: Mapped[datetime] = mapped_column(DateTime(), default=utc_now)
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    created_by_name: Mapped[str] = mapped_column(String(150))
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    payload_hash: Mapped[str] = mapped_column(String(64))


class StockReceiptItem(Base):
    __tablename__ = "stock_receipt_items"
    __table_args__ = (
        ForeignKeyConstraint(["receipt_id", "store_id"], ["stock_receipts.id", "stock_receipts.store_id"], name="fk_receipt_items_receipt_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_receipt_items_product_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["batch_id", "store_id", "product_id"], ["inventory_batches.id", "inventory_batches.store_id", "inventory_batches.product_id"], name="fk_receipt_items_batch_store_product", ondelete="RESTRICT"),
        UniqueConstraint("batch_id", name="uq_receipt_items_batch"),
        CheckConstraint("quantity_received > 0", name="ck_receipt_items_quantity"),
        CheckConstraint("purchase_cost >= 0", name="ck_receipt_items_cost"),
        Index("ix_receipt_items_receipt_store", "receipt_id", "store_id"),
        Index("ix_receipt_items_product_store", "product_id", "store_id"),
        Index("ix_receipt_items_batch_store_product", "batch_id", "store_id", "product_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    receipt_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    product_name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str] = mapped_column(String(100))
    batch_id: Mapped[int] = mapped_column(Integer)
    batch_number: Mapped[str] = mapped_column(String(100))
    quantity_received: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    purchase_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    expiry_date: Mapped[date | None] = mapped_column(Date)


class StockAdjustment(CreatedAtMixin, Base):
    __tablename__ = "stock_adjustments"
    __table_args__ = (
        UniqueConstraint("store_id", "idempotency_key", name="uq_adjustments_store_key"),
        UniqueConstraint("store_id", "correction_of_movement_id", name="uq_adjustments_store_correction"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_adjustments_product_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["batch_id", "store_id", "product_id"], ["inventory_batches.id", "inventory_batches.store_id", "inventory_batches.product_id"], name="fk_adjustments_batch_store_product", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_adjustments_creator_store", ondelete="RESTRICT"),
        CheckConstraint("quantity_change <> 0", name="ck_adjustments_quantity"),
        CheckConstraint("movement_type IN ('ADJUSTMENT_IN', 'ADJUSTMENT_OUT', 'DAMAGE', 'EXPIRY_DISPOSAL')", name="ck_adjustments_type"),
        CheckConstraint("(movement_type = 'ADJUSTMENT_IN' AND quantity_change > 0) OR (movement_type <> 'ADJUSTMENT_IN' AND quantity_change < 0)", name="ck_adjustments_direction"),
        Index("ix_adjustments_product_store", "product_id", "store_id"),
        Index("ix_adjustments_batch_store_product", "batch_id", "store_id", "product_id"),
        Index("ix_adjustments_creator_store", "created_by_user_id", "store_id"),
        Index("ix_adjustments_store_created", "store_id", "created_at"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_adjustments_store", ondelete="RESTRICT"))
    product_id: Mapped[int] = mapped_column(Integer)
    product_name: Mapped[str] = mapped_column(String(200))
    sku: Mapped[str] = mapped_column(String(100))
    movement_type: Mapped[str] = mapped_column(String(32))
    quantity_change: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    reason: Mapped[str] = mapped_column(Text)
    reference_note: Mapped[str | None] = mapped_column(String(500))
    batch_id: Mapped[int | None] = mapped_column(Integer)
    batch_number: Mapped[str | None] = mapped_column(String(100))
    expiry_date: Mapped[date | None] = mapped_column(Date)
    correction_of_movement_id: Mapped[int | None] = mapped_column(ForeignKey("stock_movements.id", name="fk_adjustments_original_movement", ondelete="RESTRICT"))
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    created_by_name: Mapped[str] = mapped_column(String(150))
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    payload_hash: Mapped[str] = mapped_column(String(64))
