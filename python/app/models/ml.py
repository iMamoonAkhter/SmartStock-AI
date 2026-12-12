"""Additive, store-owned experiment metadata; operational data remains read-only."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin


class MLTrainingRun(CreatedAtMixin, Base):
    __tablename__ = "ml_training_runs"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_ml_runs_id_store"),
        UniqueConstraint("store_id", "created_by_user_id", "request_key", name="uq_ml_runs_actor_request"),
        UniqueConstraint("active_slot", name="uq_ml_runs_global_active"),
        ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_runs_creator_store", ondelete="RESTRICT"),
        CheckConstraint("dataset_type IN ('favorita','store_history','reviewed_sales')", name="ck_ml_runs_dataset"),
        CheckConstraint("status IN ('QUEUED','VALIDATING','PREPROCESSING','TRAINING','EVALUATING','SAVING','COMPLETED','FAILED')", name="ck_ml_runs_status"),
        CheckConstraint("(status IN ('COMPLETED','FAILED') AND active_slot IS NULL) OR (status NOT IN ('COMPLETED','FAILED') AND active_slot IS NOT NULL AND active_slot = 1)", name="ck_ml_runs_active_slot"),
        Index("ix_ml_runs_store_created", "store_id", "created_at"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_ml_runs_store", ondelete="RESTRICT"))
    created_by_user_id: Mapped[int] = mapped_column(Integer)
    dataset_type: Mapped[str] = mapped_column(String(16))
    dataset_fingerprint: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    dataset_snapshot: Mapped[dict] = mapped_column(JSON)
    configuration: Mapped[dict] = mapped_column(JSON)
    request_key: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    request_hash: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    task_id: Mapped[str] = mapped_column(String(36, collation="utf8mb4_bin"))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    active_slot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    stage_history: Mapped[list] = mapped_column(JSON, default=list)
    started_at: Mapped[datetime | None] = mapped_column(DateTime())
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime())
    runtime_seconds: Mapped[float | None] = mapped_column(Double)
    error_summary: Mapped[str | None] = mapped_column(String(500))
    selected_candidate: Mapped[str | None] = mapped_column(String(64))
    selection_reason: Mapped[str | None] = mapped_column(String(500))
    result_summary: Mapped[dict] = mapped_column(JSON, default=dict)


class MLModelVersion(CreatedAtMixin, Base):
    __tablename__ = "ml_model_versions"
    __table_args__ = (
        UniqueConstraint("id", "store_id", name="uq_ml_models_id_store"),
        UniqueConstraint("training_run_id", name="uq_ml_models_run"),
        ForeignKeyConstraint(["training_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_ml_models_run_store", ondelete="RESTRICT"),
        CheckConstraint("dataset_type IN ('favorita','store_history','reviewed_sales')", name="ck_ml_models_dataset"),
        CheckConstraint("format IN ('xgboost-json','baseline-json')", name="ck_ml_models_format"),
        CheckConstraint("activation_state = 'EXPERIMENTAL_NOT_ACTIVATED'", name="ck_ml_models_inactive"),
        Index("ix_ml_models_store_created", "store_id", "created_at"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    training_run_id: Mapped[int] = mapped_column(Integer)
    dataset_type: Mapped[str] = mapped_column(String(16))
    granularity: Mapped[str] = mapped_column(String(150))
    format: Mapped[str] = mapped_column(String(32))
    artifact_reference: Mapped[str] = mapped_column(String(255))
    artifact_checksum: Mapped[str] = mapped_column(String(64, collation="utf8mb4_bin"))
    model_reference: Mapped[str | None] = mapped_column(String(255))
    model_checksum: Mapped[str | None] = mapped_column(String(64, collation="utf8mb4_bin"))
    features: Mapped[list] = mapped_column(JSON)
    encoders: Mapped[dict] = mapped_column(JSON)
    hyperparameters: Mapped[dict] = mapped_column(JSON)
    dependency_versions: Mapped[dict] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON)
    selected_candidate: Mapped[str] = mapped_column(String(64))
    runtime_seconds: Mapped[float] = mapped_column(Double)
    activation_state: Mapped[str] = mapped_column(String(32), default="EXPERIMENTAL_NOT_ACTIVATED")


class MLEvaluationResult(CreatedAtMixin, Base):
    __tablename__ = "ml_evaluation_results"
    __table_args__ = (
        UniqueConstraint("training_run_id", name="uq_ml_evaluations_run"),
        ForeignKeyConstraint(["training_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_ml_evaluations_run_store", ondelete="RESTRICT"),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(Integer)
    training_run_id: Mapped[int] = mapped_column(Integer)
    result: Mapped[dict] = mapped_column(JSON)
