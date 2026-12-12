"""Persistent, store-owned ingestion staging and analytical sales provenance."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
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
from app.models.common import TABLE_OPTIONS, CreatedAtMixin


class DatasetImport(CreatedAtMixin, Base):
    __tablename__ = "dataset_imports"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_imports_id_store"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_imports_creator_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["duplicate_of", "store_id"], ["dataset_imports.id", "dataset_imports.store_id"], name="fk_imports_duplicate_store", ondelete="RESTRICT"),
        CheckConstraint("import_type IN ('products','suppliers','sales')", name="ck_imports_type"),
        CheckConstraint("status IN ('UPLOADED','VALIDATING','READY','IMPORTING','COMPLETED','FAILED','CANCELLED')", name="ck_imports_status"),
        Index("ix_imports_store_created", "store_id", "created_at"),
        Index("ix_imports_store_checksum", "store_id", "import_type", "file_checksum"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_imports_store", ondelete="RESTRICT"))
    import_type: Mapped[str] = mapped_column(String(16))
    original_filename: Mapped[str] = mapped_column(String(255))
    file_checksum: Mapped[str] = mapped_column(String(64))
    source_system: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    status: Mapped[str] = mapped_column(String(16), default="UPLOADED")
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, default=0)
    invalid_rows: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, default=0)
    unresolved_rows: Mapped[int] = mapped_column(Integer, default=0)
    create_rows: Mapped[int] = mapped_column(Integer, default=0)
    update_rows: Mapped[int] = mapped_column(Integer, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, default=0)
    imported_rows: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    columns: Mapped[list] = mapped_column(JSON)
    configuration: Mapped[dict] = mapped_column(JSON)
    preview_hash: Mapped[str] = mapped_column(String(64), default="")
    duplicate_of: Mapped[int | None] = mapped_column(Integer)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime())
    error_summary: Mapped[str | None] = mapped_column(Text)


class DatasetImportRow(Base):
    __tablename__ = "dataset_import_rows"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_import_id", "store_id"], ["dataset_imports.id", "dataset_imports.store_id"], name="fk_import_rows_import_store", ondelete="RESTRICT"),
        UniqueConstraint("dataset_import_id", "row_number", name="uq_import_rows_number"),
        Index("ix_import_rows_store_status", "store_id", "dataset_import_id", "status"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    dataset_import_id: Mapped[int] = mapped_column(Integer)
    row_number: Mapped[int] = mapped_column(Integer)
    original: Mapped[dict] = mapped_column(JSON)
    normalized: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="invalid")
    action: Mapped[str] = mapped_column(String(16), default="reject")
    errors: Mapped[list] = mapped_column(JSON, default=list)
    unresolved_category: Mapped[str | None] = mapped_column(String(150))
    unresolved_product: Mapped[str | None] = mapped_column(String(255))


class DatasetImportError(CreatedAtMixin, Base):
    __tablename__ = "dataset_import_errors"
    __table_args__ = (
        ForeignKeyConstraint(["dataset_import_id", "store_id"], ["dataset_imports.id", "dataset_imports.store_id"], name="fk_import_errors_import_store", ondelete="RESTRICT"),
        Index("ix_import_errors_store_row", "store_id", "dataset_import_id", "row_number"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    dataset_import_id: Mapped[int] = mapped_column(Integer)
    row_number: Mapped[int] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(100))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(500))


class ImportColumnMapping(CreatedAtMixin, Base):
    __tablename__ = "import_column_mappings"
    __table_args__ = (
        UniqueConstraint("store_id", "import_type", "name", name="uq_import_mappings_store_name"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_import_mappings_creator_store", ondelete="RESTRICT"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_import_mappings_store", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(100))
    import_type: Mapped[str] = mapped_column(String(16))
    columns: Mapped[dict] = mapped_column(JSON)
    date_format: Mapped[str] = mapped_column(String(8))
    created_by_user_id: Mapped[int] = mapped_column(Integer)


class HistoricalSale(CreatedAtMixin, Base):
    __tablename__ = "historical_sales"
    __table_args__ = (
        UniqueConstraint("id", "store_id", "product_id", name="uq_sales_id_store_product"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_sales_product_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["dataset_import_id", "store_id"], ["dataset_imports.id", "dataset_imports.store_id"], name="fk_sales_import_store", ondelete="RESTRICT"),
        UniqueConstraint("store_id", "source_system", "invoice_number", "line_number", name="uq_sales_source_line"),
        CheckConstraint("quantity > 0", name="ck_sales_positive_quantity"),
        CheckConstraint("unit_price >= 0 AND discount >= 0 AND discount <= quantity * unit_price", name="ck_sales_money"),
        Index("ix_sales_store_date_product", "store_id", "sale_date", "product_id"),
        Index("ix_sales_product_store", "product_id", "store_id"),
        Index("ix_sales_import_store", "dataset_import_id", "store_id"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    sale_date: Mapped[date] = mapped_column(Date)
    invoice_number: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    line_number: Mapped[str] = mapped_column(String(32, collation="utf8mb4_bin"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    promotion_active: Mapped[bool] = mapped_column(Boolean)
    source_system: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    source_kind: Mapped[str] = mapped_column(String(32), default="IMPORTED_HISTORY")
    dataset_import_id: Mapped[int] = mapped_column(Integer)
    source_row_number: Mapped[int] = mapped_column(Integer)
    value_hash: Mapped[str] = mapped_column(String(64))
