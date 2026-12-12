"""Add store-owned, fenced ML experiments without changing operational tables.

Revision ID: 20261102_01
Revises: 20261101_01
"""

import sqlalchemy as sa

from alembic import context, op

revision = "20261102_01"
down_revision = "20261101_01"
branch_labels = None
depends_on = None
TABLES = ("ml_training_runs", "ml_model_versions", "ml_evaluation_results")
OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci"}


def created_at():
    return sa.Column("created_at", sa.DateTime(), server_default=sa.text("(UTC_TIMESTAMP())"), nullable=False)


def upgrade():
    if not context.is_offline_mode() and set(TABLES) & set(sa.inspect(op.get_bind()).get_table_names()):
        raise RuntimeError("ML tables already exist; inspect the schema before continuing.")
    op.create_table("ml_training_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("dataset_type", sa.String(16), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("dataset_snapshot", sa.JSON(), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("request_key", sa.String(64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("request_hash", sa.String(64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("task_id", sa.String(36, collation="utf8mb4_bin"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("active_slot", sa.Integer(), nullable=True),
        sa.Column("claim_token", sa.String(64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("stage_history", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("runtime_seconds", sa.Double(), nullable=True),
        sa.Column("error_summary", sa.String(500), nullable=True),
        sa.Column("selected_candidate", sa.String(64), nullable=True),
        sa.Column("selection_reason", sa.String(500), nullable=True),
        sa.Column("result_summary", sa.JSON(), nullable=False),
        created_at(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "store_id", name="uq_ml_runs_id_store"),
        sa.UniqueConstraint("store_id", "created_by_user_id", "request_key", name="uq_ml_runs_actor_request"),
        sa.UniqueConstraint("active_slot", name="uq_ml_runs_global_active"),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name="fk_ml_runs_store", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by_user_id", "store_id"], ["store_memberships.user_id", "store_memberships.store_id"], name="fk_ml_runs_creator_store", ondelete="RESTRICT"),
        sa.CheckConstraint("dataset_type IN ('favorita','store_history')", name="ck_ml_runs_dataset"),
        sa.CheckConstraint("status IN ('QUEUED','VALIDATING','PREPROCESSING','TRAINING','EVALUATING','SAVING','COMPLETED','FAILED')", name="ck_ml_runs_status"),
        sa.CheckConstraint("(status IN ('COMPLETED','FAILED') AND active_slot IS NULL) OR (status NOT IN ('COMPLETED','FAILED') AND active_slot IS NOT NULL AND active_slot = 1)", name="ck_ml_runs_active_slot"),
        **OPTIONS)
    op.create_index("ix_ml_runs_store_created", "ml_training_runs", ["store_id", "created_at"])
    op.create_table("ml_model_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("training_run_id", sa.Integer(), nullable=False),
        sa.Column("dataset_type", sa.String(16), nullable=False),
        sa.Column("granularity", sa.String(150), nullable=False),
        sa.Column("format", sa.String(32), nullable=False),
        sa.Column("artifact_reference", sa.String(255), nullable=False),
        sa.Column("artifact_checksum", sa.String(64, collation="utf8mb4_bin"), nullable=False),
        sa.Column("model_reference", sa.String(255), nullable=True),
        sa.Column("model_checksum", sa.String(64, collation="utf8mb4_bin"), nullable=True),
        sa.Column("features", sa.JSON(), nullable=False),
        sa.Column("encoders", sa.JSON(), nullable=False),
        sa.Column("hyperparameters", sa.JSON(), nullable=False),
        sa.Column("dependency_versions", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("selected_candidate", sa.String(64), nullable=False),
        sa.Column("runtime_seconds", sa.Double(), nullable=False),
        sa.Column("activation_state", sa.String(32), nullable=False),
        created_at(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "store_id", name="uq_ml_models_id_store"),
        sa.UniqueConstraint("training_run_id", name="uq_ml_models_run"),
        sa.ForeignKeyConstraint(["training_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_ml_models_run_store", ondelete="RESTRICT"),
        sa.CheckConstraint("dataset_type IN ('favorita','store_history')", name="ck_ml_models_dataset"),
        sa.CheckConstraint("format IN ('xgboost-json','baseline-json')", name="ck_ml_models_format"),
        sa.CheckConstraint("activation_state = 'EXPERIMENTAL_NOT_ACTIVATED'", name="ck_ml_models_inactive"),
        **OPTIONS)
    op.create_index("ix_ml_models_store_created", "ml_model_versions", ["store_id", "created_at"])
    op.create_table("ml_evaluation_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("store_id", sa.Integer(), nullable=False),
        sa.Column("training_run_id", sa.Integer(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        created_at(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("training_run_id", name="uq_ml_evaluations_run"),
        sa.ForeignKeyConstraint(["training_run_id", "store_id"], ["ml_training_runs.id", "ml_training_runs.store_id"], name="fk_ml_evaluations_run_store", ondelete="RESTRICT"),
        **OPTIONS)


def downgrade():
    if not context.is_offline_mode():
        for name in TABLES:
            if op.get_bind().execute(sa.text(f"SELECT 1 FROM {name} LIMIT 1")).first():
                raise RuntimeError("Refusing to remove populated ML tables; preserve experiment provenance.")
    op.drop_table("ml_evaluation_results")
    op.drop_index("ix_ml_models_store_created", table_name="ml_model_versions")
    op.drop_table("ml_model_versions")
    op.drop_index("ix_ml_runs_store_created", table_name="ml_training_runs")
    op.drop_table("ml_training_runs")
