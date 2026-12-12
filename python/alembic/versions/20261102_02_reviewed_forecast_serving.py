"""Add reviewed releases and immutable forecasts, never alter original tables."""

import sqlalchemy as sa

from alembic import context, op

revision = "20261102_02"
down_revision = "20261102_01"
branch_labels = None
depends_on = None
TABLES = ('ml_model_releases', 'ml_model_activation_events', 'ml_forecast_runs', 'ml_forecast_points', 'ml_reorder_assessments')


def upgrade():
    if not context.is_offline_mode() and set(TABLES) & set(sa.inspect(op.get_bind()).get_table_names()):
        raise RuntimeError("Serving tables already exist; inspect before continuing.")
    op.create_table('ml_model_releases',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('source_version_id', sa.Integer(), nullable=False),
    sa.Column('source_run_id', sa.Integer(), nullable=False),
    sa.Column('selected_candidate', sa.String(length=64), nullable=False),
    sa.Column('horizon', sa.Integer(), nullable=False),
    sa.Column('training_cutoff', sa.Date(), nullable=False),
    sa.Column('as_of', sa.DateTime(), nullable=False),
    sa.Column('dataset_fingerprint', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('catalog_fingerprint', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('request_key', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('request_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('task_id', sa.String(length=36, collation='utf8mb4_bin'), nullable=False),
    sa.Column('claim_token', sa.String(length=64, collation='utf8mb4_bin'), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('active_slot', sa.Integer(), nullable=True),
    sa.Column('active_horizon', sa.Integer(), nullable=True),
    sa.Column('artifact_reference', sa.String(length=255), nullable=True),
    sa.Column('artifact_checksum', sa.String(length=64, collation='utf8mb4_bin'), nullable=True),
    sa.Column('qa', sa.JSON(), nullable=False),
    sa.Column('policy', sa.JSON(), nullable=False),
    sa.Column('stage_history', sa.JSON(), nullable=False),
    sa.Column('started_at', sa.DateTime(), nullable=True),
    sa.Column('heartbeat_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('activated_at', sa.DateTime(), nullable=True),
    sa.Column('error_summary', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("(status = 'ACTIVE' AND active_horizon IS NOT NULL AND active_horizon = 7) OR (status <> 'ACTIVE' AND active_horizon IS NULL)", name='ck_ml_releases_activation'),
    sa.CheckConstraint("(status IN ('QUEUED','REFITTING') AND active_slot IS NOT NULL AND active_slot = 1) OR (status NOT IN ('QUEUED','REFITTING') AND active_slot IS NULL)", name='ck_ml_releases_cpu'),
    sa.CheckConstraint("status IN ('QUEUED','REFITTING','READY','FAILED','ACTIVE','INACTIVE')", name='ck_ml_releases_status'),
    sa.CheckConstraint('horizon = 7', name='ck_ml_releases_horizon'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_ml_releases_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['source_run_id', 'store_id'], ['ml_training_runs.id', 'ml_training_runs.store_id'], name='fk_ml_releases_run_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['source_version_id', 'store_id'], ['ml_model_versions.id', 'ml_model_versions.store_id'], name='fk_ml_releases_version_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('active_slot', name='uq_ml_releases_cpu_slot'),
    sa.UniqueConstraint('id', 'store_id', name='uq_ml_releases_id_store'),
    sa.UniqueConstraint('store_id', 'active_horizon', name='uq_ml_releases_active_horizon'),
    sa.UniqueConstraint('store_id', 'created_by_user_id', 'request_key', name='uq_ml_releases_request'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_ml_releases_store_created', 'ml_model_releases', ['store_id', 'created_at'], unique=False)
    op.create_table('ml_model_activation_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('release_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=False),
    sa.Column('request_key', sa.String(length=64, collation='utf8mb4_bin'), nullable=True),
    sa.Column('request_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=True),
    sa.Column('result_snapshot', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("action IN ('ACTIVATE','DEACTIVATE','SUPERSEDE')", name='ck_ml_activation_action'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_ml_activation_actor_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['release_id', 'store_id'], ['ml_model_releases.id', 'ml_model_releases.store_id'], name='fk_ml_activation_release_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'actor_user_id', 'request_key', name='uq_ml_activation_request'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_ml_activation_store_created', 'ml_model_activation_events', ['store_id', 'created_at'], unique=False)
    op.create_table('ml_forecast_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('release_id', sa.Integer(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('request_key', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('request_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('horizon', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('as_of', sa.DateTime(), nullable=False),
    sa.Column('fully_observed_through', sa.Date(), nullable=False),
    sa.Column('forecast_from', sa.Date(), nullable=False),
    sa.Column('forecast_through', sa.Date(), nullable=False),
    sa.Column('dataset_fingerprint', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('catalog_fingerprint', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("horizon = 7 AND status = 'COMPLETED'", name='ck_ml_forecasts_completed_7'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_ml_forecasts_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['release_id', 'store_id'], ['ml_model_releases.id', 'ml_model_releases.store_id'], name='fk_ml_forecasts_release_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_ml_forecasts_id_store'),
    sa.UniqueConstraint('store_id', 'created_by_user_id', 'request_key', name='uq_ml_forecasts_request'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_ml_forecasts_store_created', 'ml_forecast_runs', ['store_id', 'created_at'], unique=False)
    op.create_table('ml_forecast_points',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('forecast_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('forecast_date', sa.Date(), nullable=False),
    sa.Column('predicted_quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('qa_flags', sa.JSON(), nullable=False),
    sa.CheckConstraint('predicted_quantity >= 0', name='ck_ml_points_nonnegative'),
    sa.ForeignKeyConstraint(['forecast_id', 'store_id'], ['ml_forecast_runs.id', 'ml_forecast_runs.store_id'], name='fk_ml_points_forecast_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_ml_points_product_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('forecast_id', 'product_id', 'forecast_date', name='uq_ml_forecast_points_day'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_ml_points_store_forecast', 'ml_forecast_points', ['store_id', 'forecast_id'], unique=False)
    op.create_table('ml_reorder_assessments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('forecast_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('request_key', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('request_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_ml_reorder_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['forecast_id', 'store_id'], ['ml_forecast_runs.id', 'ml_forecast_runs.store_id'], name='fk_ml_reorder_forecast_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_ml_reorder_product_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'created_by_user_id', 'request_key', name='uq_ml_reorder_request'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_ml_reorder_store_created', 'ml_reorder_assessments', ['store_id', 'created_at'], unique=False)


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("A read-only populated-table guard requires a live downgrade review.")
    for name in TABLES:
        if op.get_bind().execute(sa.text(f"SELECT 1 FROM {name} LIMIT 1")).first() is not None:
            raise RuntimeError("Serving tables contain durable audit data; downgrade refused.")
    for name in reversed(TABLES):
        op.drop_table(name)
