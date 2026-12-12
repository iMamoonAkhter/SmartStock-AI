"""Additive quality metadata; all operational facts remain authoritative."""

from datetime import date

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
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
    return ForeignKeyConstraint(["store_id"], ["stores.id"], name=f"fk_dq_{name}_store", ondelete="RESTRICT")


def _actor(name):
    return ForeignKeyConstraint(["actor_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name=f"fk_dq_{name}_actor", ondelete="RESTRICT")


class SalesSource(CreatedAtMixin, Base):
    __tablename__ = "sales_source_registry"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_dq_sources_id_store"),
        UniqueConstraint("store_id", "source_system", name="uq_dq_sources_identity"),
        _store("sources"), _actor("sources"),
        CheckConstraint("source_kind IN ('POS_LIVE','IMPORTED_HISTORY') AND classification IN ('TEST','UNVERIFIED','VERIFIED_REAL') AND version > 0", name="ck_dq_sources_policy"),
        CheckConstraint("invoice_namespace IN ('UNMAPPED','SMARTSTOCK_RECEIPT')", name="ck_dq_sources_namespace"),
        Index("ix_dq_sources_store_enabled", "store_id", "enabled"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    source_system: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    source_kind: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(150))
    classification: Mapped[str] = mapped_column(String(24))
    enabled: Mapped[bool] = mapped_column(Boolean)
    required_daily: Mapped[bool] = mapped_column(Boolean)
    scope: Mapped[str] = mapped_column(String(200))
    invoice_namespace: Mapped[str] = mapped_column(String(32))
    verification_reference: Mapped[str] = mapped_column(String(500))
    version: Mapped[int] = mapped_column(Integer)


class SalesSourceEvent(CreatedAtMixin, Base):
    __tablename__ = "sales_source_events"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "store_id"], ["sales_source_registry.id", "sales_source_registry.store_id"], name="fk_dq_source_events_source", ondelete="RESTRICT"),
        _actor("source_events"), UniqueConstraint("source_id", "version", name="uq_dq_source_events_version"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    evidence: Mapped[dict] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))


class SalesDayCoverage(CreatedAtMixin, Base):
    __tablename__ = "sales_day_coverage"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_dq_days_id_store"),
        UniqueConstraint("store_id", "local_date", name="uq_dq_days_store_date"),
        _store("days"), _actor("days"),
        CheckConstraint("status IN ('UNKNOWN','INCOMPLETE','VERIFIED_COMPLETE','REOPENED') AND version > 0", name="ck_dq_days_status"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    local_date: Mapped[date] = mapped_column(Date)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    policy_fingerprint: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict] = mapped_column(JSON)


class SalesDayCoverageEvent(CreatedAtMixin, Base):
    __tablename__ = "sales_day_coverage_events"
    __table_args__ = (
        ForeignKeyConstraint(["coverage_id", "store_id"], ["sales_day_coverage.id", "sales_day_coverage.store_id"], name="fk_dq_day_events_day", ondelete="RESTRICT"),
        _actor("day_events"), UniqueConstraint("coverage_id", "version", name="uq_dq_day_events_version"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    coverage_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    evidence: Mapped[dict] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))


class SalesOverlapCase(CreatedAtMixin, Base):
    __tablename__ = "sales_overlap_cases"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_dq_cases_id_store"),
        UniqueConstraint("store_id", "case_key", name="uq_dq_cases_key"),
        UniqueConstraint("store_id", "historical_sale_id", "pos_item_id", name="uq_dq_cases_pair"),
        ForeignKeyConstraint(["historical_sale_id", "store_id", "product_id"], ["historical_sales.id", "historical_sales.store_id", "historical_sales.product_id"], name="fk_dq_cases_import", ondelete="RESTRICT"),
        ForeignKeyConstraint(["pos_item_id", "store_id", "product_id"], ["pos_sale_items.id", "pos_sale_items.store_id", "pos_sale_items.product_id"], name="fk_dq_cases_pos", ondelete="RESTRICT"),
        _actor("cases"),
        CheckConstraint("status IN ('OPEN','RESOLVED') AND version > 0", name="ck_dq_cases_status"),
        Index("ix_dq_cases_store_day", "store_id", "local_date", "status"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    case_key: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    historical_sale_id: Mapped[int] = mapped_column(Integer)
    pos_item_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    local_date: Mapped[date] = mapped_column(Date)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer)
    evidence: Mapped[dict] = mapped_column(JSON)


class SalesOverlapResolution(CreatedAtMixin, Base):
    __tablename__ = "sales_overlap_resolutions"
    __table_args__ = (
        ForeignKeyConstraint(["case_id", "store_id"], ["sales_overlap_cases.id", "sales_overlap_cases.store_id"], name="fk_dq_resolutions_case", ondelete="RESTRICT"),
        _actor("resolutions"), UniqueConstraint("case_id", "version", name="uq_dq_resolutions_version"),
        CheckConstraint("decision IN ('DISTINCT','DUPLICATE_EXCLUDE_IMPORTED','DUPLICATE_EXCLUDE_POS','EXCLUDE_BOTH')", name="ck_dq_resolutions_decision"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    case_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(1000))
    evidence_reference: Mapped[str] = mapped_column(String(500))
    snapshot: Mapped[dict] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64))


class SalesTrainingPreview(CreatedAtMixin, Base):
    __tablename__ = "sales_training_preview_snapshots"
    __table_args__ = (_store("previews"), _actor("previews"), Index("ix_dq_previews_store_created", "store_id", "created_at"), TABLE_OPTIONS)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    policy_fingerprint: Mapped[str] = mapped_column(String(64))
    checksum: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)


class SalesQualityIntent(CreatedAtMixin, Base):
    __tablename__ = "sales_quality_write_intents"
    __table_args__ = (
        _store("intents"), _actor("intents"),
        UniqueConstraint("store_id", "idempotency_key", name="uq_dq_intents_key"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(128, collation="utf8mb4_bin"))
    operation: Mapped[str] = mapped_column(String(100))
    payload_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON)
