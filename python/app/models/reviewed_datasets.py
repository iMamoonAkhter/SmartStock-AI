"""Dedicated immutable reviewed training lineage and audited approvals."""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin


def _store(name):
    return ForeignKeyConstraint(["store_id"], ["stores.id"], name=f"fk_reviewed_{name}_store", ondelete="RESTRICT")


def _actor(name):
    return ForeignKeyConstraint(["actor_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name=f"fk_reviewed_{name}_actor", ondelete="RESTRICT")


def _dataset(name):
    return ForeignKeyConstraint(["dataset_id", "store_id"], ["ml_reviewed_datasets.id", "ml_reviewed_datasets.store_id"], name=f"fk_reviewed_{name}_dataset", ondelete="RESTRICT")


class ReviewedDataset(CreatedAtMixin, Base):
    __tablename__ = "ml_reviewed_datasets"
    __table_args__ = (
        _store("datasets"), _actor("datasets"),
        UniqueConstraint("id", "store_id", name="uq_reviewed_datasets_id_store"),
        CheckConstraint("status IN ('INELIGIBLE','AWAITING_APPROVAL','APPROVED') AND version > 0 AND date_to >= date_from", name="ck_reviewed_datasets_state"),
        Index("ix_reviewed_datasets_store_created", "store_id", "created_at"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    manifest_hash: Mapped[str] = mapped_column(String(64))
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    catalog_fingerprint: Mapped[str] = mapped_column(String(64))
    selection: Mapped[dict] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime())


class ReviewedDatasetSource(Base):
    __tablename__ = "ml_reviewed_dataset_sources"
    __table_args__ = (
        _dataset("sources"),
        ForeignKeyConstraint(["source_id", "store_id"], ["sales_source_registry.id", "sales_source_registry.store_id"], name="fk_reviewed_sources_native", ondelete="RESTRICT"),
        UniqueConstraint("dataset_id", "source_id", name="uq_reviewed_sources_identity"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    store_id: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[int] = mapped_column(Integer)
    source_version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)


class ReviewedDatasetProduct(Base):
    __tablename__ = "ml_reviewed_dataset_products"
    __table_args__ = (
        _dataset("products"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_reviewed_products_native", ondelete="RESTRICT"),
        UniqueConstraint("dataset_id", "product_id", name="uq_reviewed_products_identity"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    store_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    sku: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(32))
    identity_evidence_reference: Mapped[str] = mapped_column(String(500))
    snapshot: Mapped[dict] = mapped_column(JSON)


class ReviewedDatasetBlock(Base):
    __tablename__ = "ml_reviewed_dataset_blocks"
    __table_args__ = (
        _dataset("blocks"),
        UniqueConstraint("dataset_id", "position", name="uq_reviewed_blocks_position"),
        UniqueConstraint("dataset_id", "date_from", name="uq_reviewed_blocks_start"),
        CheckConstraint("position > 0 AND date_to >= date_from AND raw_fact_count >= 0", name="ck_reviewed_blocks_bounds"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    store_id: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    block_hash: Mapped[str] = mapped_column(String(64))
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    policy_fingerprint: Mapped[str] = mapped_column(String(64))
    coverage_fingerprint: Mapped[str] = mapped_column(String(64))
    raw_fact_count: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)


class ReviewedDatasetEvent(CreatedAtMixin, Base):
    __tablename__ = "ml_reviewed_dataset_events"
    __table_args__ = (
        _dataset("events"), _actor("events"),
        UniqueConstraint("dataset_id", "version", name="uq_reviewed_events_version"),
        CheckConstraint("action IN ('ASSESS','APPROVE','TRAIN_SUBMIT') AND version > 0", name="ck_reviewed_events_action"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    evidence_reference: Mapped[str] = mapped_column(String(500))
    content_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)


class ReviewedDatasetWriteIntent(CreatedAtMixin, Base):
    __tablename__ = "ml_reviewed_dataset_write_intents"
    __table_args__ = (
        _store("intents"), _actor("intents"),
        UniqueConstraint("store_id", "actor_user_id", "idempotency_key", name="uq_reviewed_intents_key"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    operation: Mapped[str] = mapped_column(String(100))
    payload_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)


class ReviewedDatasetTrainingLink(CreatedAtMixin, Base):
    __tablename__ = "ml_reviewed_dataset_training_links"
    __table_args__ = (
        _dataset("training_links"), _actor("training_links"),
        ForeignKeyConstraint(["training_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_reviewed_training_links_run", ondelete="RESTRICT"),
        UniqueConstraint("training_run_id", name="uq_reviewed_training_links_run"),
        CheckConstraint("approved_version > 1", name="ck_reviewed_training_links_approval"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    store_id: Mapped[int] = mapped_column(Integer)
    training_run_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    approved_version: Mapped[int] = mapped_column(Integer)
    manifest_hash: Mapped[str] = mapped_column(String(64))
