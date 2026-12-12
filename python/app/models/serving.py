"""Additive reviewed releases and immutable decision-support snapshots."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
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


class MLModelRelease(CreatedAtMixin, Base):
    __tablename__ = "ml_model_releases"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_ml_releases_id_store"),
        UniqueConstraint("store_id", "created_by_user_id", "request_key", name="uq_ml_releases_request"),
        UniqueConstraint("active_slot", name="uq_ml_releases_cpu_slot"),
        UniqueConstraint("store_id", "active_horizon", name="uq_ml_releases_active_horizon"),
        ForeignKeyConstraint(["source_version_id", "store_id"], ["ml_model_versions.id", "ml_model_versions.store_id"], name="fk_ml_releases_version_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["source_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_ml_releases_run_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_releases_creator_store", ondelete="RESTRICT"),
        CheckConstraint("horizon = 7", name="ck_ml_releases_horizon"),
        CheckConstraint("status IN ('QUEUED','REFITTING','READY','FAILED','ACTIVE','INACTIVE')", name="ck_ml_releases_status"),
        CheckConstraint("(status = 'ACTIVE' AND active_horizon IS NOT NULL AND active_horizon = 7) OR (status <> 'ACTIVE' AND active_horizon IS NULL)", name="ck_ml_releases_activation"),
        CheckConstraint("(status IN ('QUEUED','REFITTING') AND active_slot IS NOT NULL AND active_slot = 1) OR (status NOT IN ('QUEUED','REFITTING') AND active_slot IS NULL)", name="ck_ml_releases_cpu"),
        Index("ix_ml_releases_store_created", "store_id", "created_at"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    source_version_id: Mapped[int] = mapped_column(Integer)
    source_run_id: Mapped[int] = mapped_column(Integer)
    selected_candidate: Mapped[str] = mapped_column(String(64))
    horizon: Mapped[int] = mapped_column(Integer, default=7)
    training_cutoff: Mapped[date] = mapped_column(Date)
    as_of: Mapped[datetime] = mapped_column(DateTime)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    catalog_fingerprint: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_key: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    task_id: Mapped[str] = mapped_column(String(36, collation="utf8mb4_bin"))
    claim_token: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    active_slot: Mapped[int | None] = mapped_column(Integer)
    active_horizon: Mapped[int | None] = mapped_column(Integer)
    artifact_reference: Mapped[str | None] = mapped_column(String(255))
    artifact_checksum: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    qa: Mapped[dict] = mapped_column(JSON, default=dict)
    policy: Mapped[dict] = mapped_column(JSON, default=dict)
    stage_history: Mapped[list] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime)
    error_summary: Mapped[str | None] = mapped_column(String(500))


class MLModelActivationEvent(CreatedAtMixin, Base):
    __tablename__ = "ml_model_activation_events"
    __table_args__ = (
        UniqueConstraint("store_id", "actor_user_id", "request_key", name="uq_ml_activation_request"),
        ForeignKeyConstraint(["release_id", "store_id"], ["ml_model_releases.id", "ml_model_releases.store_id"], name="fk_ml_activation_release_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["actor_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_activation_actor_store", ondelete="RESTRICT"),
        CheckConstraint("action IN ('ACTIVATE','DEACTIVATE','SUPERSEDE')", name="ck_ml_activation_action"),
        Index("ix_ml_activation_store_created", "store_id", "created_at"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    release_id: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))
    request_key: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_hash: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    result_snapshot: Mapped[dict | None] = mapped_column(JSON)


class MLForecastRun(CreatedAtMixin, Base):
    __tablename__ = "ml_forecast_runs"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_ml_forecasts_id_store"),
        UniqueConstraint("store_id", "created_by_user_id", "request_key", name="uq_ml_forecasts_request"),
        ForeignKeyConstraint(["release_id", "store_id"], ["ml_model_releases.id", "ml_model_releases.store_id"], name="fk_ml_forecasts_release_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_forecasts_creator_store", ondelete="RESTRICT"),
        CheckConstraint("horizon = 7 AND status = 'COMPLETED'", name="ck_ml_forecasts_completed_7"),
        Index("ix_ml_forecasts_store_created", "store_id", "created_at"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    release_id: Mapped[int] = mapped_column(Integer)
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    request_key: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    horizon: Mapped[int] = mapped_column(Integer, default=7)
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED")
    as_of: Mapped[datetime] = mapped_column(DateTime)
    fully_observed_through: Mapped[date] = mapped_column(Date)
    forecast_from: Mapped[date] = mapped_column(Date)
    forecast_through: Mapped[date] = mapped_column(Date)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    catalog_fingerprint: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    snapshot: Mapped[dict] = mapped_column(JSON)


class MLForecastPoint(Base):
    __tablename__ = "ml_forecast_points"
    __table_args__ = (
        UniqueConstraint("forecast_id", "product_id", "forecast_date", name="uq_ml_forecast_points_day"),
        ForeignKeyConstraint(["forecast_id", "store_id"], ["ml_forecast_runs.id", "ml_forecast_runs.store_id"], name="fk_ml_points_forecast_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_ml_points_product_store", ondelete="RESTRICT"),
        CheckConstraint("predicted_quantity >= 0", name="ck_ml_points_nonnegative"),
        Index("ix_ml_points_store_forecast", "store_id", "forecast_id"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    forecast_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    forecast_date: Mapped[date] = mapped_column(Date)
    predicted_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    qa_flags: Mapped[list] = mapped_column(JSON, default=list)


class MLReorderAssessment(CreatedAtMixin, Base):
    __tablename__ = "ml_reorder_assessments"
    __table_args__ = (
        UniqueConstraint("store_id", "created_by_user_id", "request_key", name="uq_ml_reorder_request"),
        ForeignKeyConstraint(["forecast_id", "store_id"], ["ml_forecast_runs.id", "ml_forecast_runs.store_id"], name="fk_ml_reorder_forecast_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["product_id", "store_id"], ["products.id", "products.store_id"], name="fk_ml_reorder_product_store", ondelete="RESTRICT"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_reorder_creator_store", ondelete="RESTRICT"),
        Index("ix_ml_reorder_store_created", "store_id", "created_at"), TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    forecast_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    request_key: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    snapshot: Mapped[dict] = mapped_column(JSON)
