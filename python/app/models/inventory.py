"""Future inventory schema only; no stock mutation or product workflows."""

from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin, TimestampMixin
from app.models.identity import Store, StoreMembership


class Category(TimestampMixin, Base):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("store_id", "name", name="uq_categories_store_name"),
        UniqueConstraint("id", "store_id", name="uq_categories_id_store"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_categories_store", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    store: Mapped[Store] = relationship()


class Supplier(TimestampMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_suppliers_id_store"),
        Index("ix_suppliers_store_name", "store_id", "name"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_suppliers_store", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(150))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(254))
    address: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    store: Mapped[Store] = relationship()


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_products_id_store"),
        UniqueConstraint("store_id", "sku", name="uq_products_store_sku"),
        UniqueConstraint("store_id", "barcode", name="uq_products_store_barcode"),
        ForeignKeyConstraint(
            ["category_id", "store_id"], ["categories.id", "categories.store_id"],
            name="fk_products_category_store", ondelete="RESTRICT",
        ),
        CheckConstraint("purchase_price >= 0", name="ck_products_purchase_price"),
        CheckConstraint("selling_price >= 0", name="ck_products_selling_price"),
        CheckConstraint("minimum_stock >= 0", name="ck_products_minimum_stock"),
        Index("ix_products_category_store", "category_id", "store_id"),
        Index("ix_products_store_name", "store_id", "name"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_products_store", ondelete="RESTRICT"))
    category_id: Mapped[int] = mapped_column(Integer)
    sku: Mapped[str] = mapped_column(String(100))
    barcode: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    purchase_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    selling_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    minimum_stock: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal(0), server_default="0")
    unit: Mapped[str] = mapped_column(String(32), default="unit", server_default="unit")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    store: Mapped[Store] = relationship(foreign_keys=[store_id])
    # Store-scoped relationships are read-only so association assignment cannot
    # silently rewrite the owner. Future write services must validate explicit IDs.
    category: Mapped[Category] = relationship(viewonly=True)


class InventoryBatch(CreatedAtMixin, Base):
    __tablename__ = "inventory_batches"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_batches_id_store"),
        UniqueConstraint("id", "store_id", "product_id", name="uq_batches_id_store_product"),
        ForeignKeyConstraint(
            ["product_id", "store_id"], ["products.id", "products.store_id"],
            name="fk_batches_product_store", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["supplier_id", "store_id"], ["suppliers.id", "suppliers.store_id"],
            name="fk_batches_supplier_store", ondelete="RESTRICT",
        ),
        CheckConstraint("received_quantity >= 0", name="ck_batches_received_quantity"),
        CheckConstraint("remaining_quantity >= 0 AND remaining_quantity <= received_quantity", name="ck_batches_remaining_quantity"),
        Index("ix_batches_product_store", "product_id", "store_id"),
        Index("ix_batches_supplier_store", "supplier_id", "store_id"),
        Index("ix_batches_store_expiry", "store_id", "expiry_date"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_batches_store", ondelete="RESTRICT"))
    product_id: Mapped[int] = mapped_column(Integer)
    supplier_id: Mapped[int | None] = mapped_column(Integer)
    batch_number: Mapped[str | None] = mapped_column(String(100))
    received_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    expiry_date: Mapped[date | None] = mapped_column(Date)
    store: Mapped[Store] = relationship(foreign_keys=[store_id])
    product: Mapped[Product] = relationship(viewonly=True)
    supplier: Mapped[Supplier | None] = relationship(viewonly=True)


class StockMovement(CreatedAtMixin, Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        UniqueConstraint("pos_sale_allocation_id", name="uq_movements_pos_sale_allocation"),
        UniqueConstraint("pos_return_allocation_id", name="uq_movements_pos_return_allocation"),
        ForeignKeyConstraint(
            ["pos_sale_allocation_id", "store_id", "product_id", "batch_id"],
            ["pos_sale_batch_allocations.id", "pos_sale_batch_allocations.store_id", "pos_sale_batch_allocations.product_id", "pos_sale_batch_allocations.batch_id"],
            name="fk_movements_pos_sale_allocation", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["pos_return_allocation_id", "store_id", "product_id", "batch_id"],
            ["pos_return_allocations.id", "pos_return_allocations.store_id", "pos_return_allocations.product_id", "pos_return_allocations.batch_id"],
            name="fk_movements_pos_return_allocation", ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(movement_type = 'SALE' AND quantity_change < 0 AND pos_sale_allocation_id IS NOT NULL AND pos_return_allocation_id IS NULL AND batch_id IS NOT NULL AND created_by_user_id IS NOT NULL AND reference_type IS NOT NULL AND reference_type = 'POS_SALE' AND reference_id IS NOT NULL) OR "
            "(movement_type = 'RETURN' AND quantity_change > 0 AND pos_return_allocation_id IS NOT NULL AND pos_sale_allocation_id IS NULL AND batch_id IS NOT NULL AND created_by_user_id IS NOT NULL AND reference_type IS NOT NULL AND reference_type = 'POS_RETURN' AND reference_id IS NOT NULL) OR "
            "(movement_type NOT IN ('SALE','RETURN') AND pos_sale_allocation_id IS NULL AND pos_return_allocation_id IS NULL)",
            name="ck_movements_pos_lineage",
        ),
        ForeignKeyConstraint(
            ["product_id", "store_id"], ["products.id", "products.store_id"],
            name="fk_movements_product_store", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["batch_id", "store_id", "product_id"],
            ["inventory_batches.id", "inventory_batches.store_id", "inventory_batches.product_id"],
            name="fk_movements_batch_store_product", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["created_by_user_id", "store_id"],
            ["store_memberships.user_id", "store_memberships.store_id"],
            name="fk_movements_creator_membership", ondelete="RESTRICT",
        ),
        CheckConstraint("quantity_change <> 0", name="ck_movements_quantity_nonzero"),
        Index("ix_movements_product_store", "product_id", "store_id"),
        Index("ix_movements_batch_store_product", "batch_id", "store_id", "product_id"),
        Index("ix_movements_creator_store", "created_by_user_id", "store_id"),
        Index("ix_movements_store_created", "store_id", "created_at"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_movements_store", ondelete="RESTRICT"))
    product_id: Mapped[int] = mapped_column(Integer)
    batch_id: Mapped[int | None] = mapped_column(Integer)
    movement_type: Mapped[str] = mapped_column(String(32))
    quantity_change: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    reference_type: Mapped[str | None] = mapped_column(String(64))
    reference_id: Mapped[str | None] = mapped_column(String(128))
    created_by_user_id: Mapped[int | None] = mapped_column(Integer)
    pos_sale_allocation_id: Mapped[int | None] = mapped_column(Integer)
    pos_return_allocation_id: Mapped[int | None] = mapped_column(Integer)
    store: Mapped[Store] = relationship(foreign_keys=[store_id])
    product: Mapped[Product] = relationship(viewonly=True)
    batch: Mapped[InventoryBatch | None] = relationship(viewonly=True)
    created_by_membership: Mapped[StoreMembership | None] = relationship(viewonly=True)
