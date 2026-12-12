"""Reviewed observed-sales approvals and immutable lineage; evaluated origin only.

Revision ID: 20261110_01
Revises: 20261108_01
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "20261110_01"
down_revision: str | Sequence[str] | None = "20261108_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ['ml_reviewed_dataset_blocks', 'ml_reviewed_dataset_events', 'ml_reviewed_dataset_products', 'ml_reviewed_dataset_sources', 'ml_reviewed_dataset_training_links', 'ml_reviewed_dataset_write_intents', 'ml_reviewed_datasets']


def upgrade() -> None:
    if not context.is_offline_mode():
        bind = op.get_bind()
        inspector = sa.inspect(bind)
        if set(NEW_TABLES) & set(inspector.get_table_names()):
            raise RuntimeError("Unexpected reviewed-sales tables exist; inspect schema before continuing.")
        for table_name, constraint_name in [("ml_training_runs", "ck_ml_runs_dataset"), ("ml_model_versions", "ck_ml_models_dataset")]:
            if not any(item["name"] == constraint_name for item in inspector.get_check_constraints(table_name)):
                raise RuntimeError("Expected legacy origin constraint is missing; inspect schema before continuing.")
            if bind.scalar(sa.text(f"SELECT 1 FROM {table_name} WHERE dataset_type NOT IN ('favorita','store_history') LIMIT 1")):
                raise RuntimeError("Unexpected existing ML origin values require manual review.")

    op.create_table('ml_reviewed_dataset_write_intents',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('operation', sa.String(length=100), nullable=False),
    sa.Column('payload_hash', sa.String(length=64), nullable=False),
    sa.Column('result', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_reviewed_intents_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_reviewed_intents_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'actor_user_id', 'idempotency_key', name='uq_reviewed_intents_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('ml_reviewed_datasets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('date_from', sa.Date(), nullable=False),
    sa.Column('date_to', sa.Date(), nullable=False),
    sa.Column('timezone', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('manifest_hash', sa.String(length=64), nullable=False),
    sa.Column('source_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('catalog_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('selection', sa.JSON(), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('approved_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("status IN ('INELIGIBLE','AWAITING_APPROVAL','APPROVED') AND version > 0 AND date_to >= date_from", name='ck_reviewed_datasets_state'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_reviewed_datasets_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_reviewed_datasets_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_reviewed_datasets_id_store'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_reviewed_datasets_store_created', 'ml_reviewed_datasets', ['store_id', 'created_at'], unique=False)
    op.create_table('ml_reviewed_dataset_blocks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('dataset_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('date_from', sa.Date(), nullable=False),
    sa.Column('date_to', sa.Date(), nullable=False),
    sa.Column('block_hash', sa.String(length=64), nullable=False),
    sa.Column('source_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('policy_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('coverage_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('raw_fact_count', sa.Integer(), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.CheckConstraint('position > 0 AND date_to >= date_from AND raw_fact_count >= 0', name='ck_reviewed_blocks_bounds'),
    sa.ForeignKeyConstraint(['dataset_id', 'store_id'], ['ml_reviewed_datasets.id', 'ml_reviewed_datasets.store_id'], name='fk_reviewed_blocks_dataset', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_id', 'date_from', name='uq_reviewed_blocks_start'),
    sa.UniqueConstraint('dataset_id', 'position', name='uq_reviewed_blocks_position'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('ml_reviewed_dataset_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('dataset_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('evidence_reference', sa.String(length=500), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("action IN ('ASSESS','APPROVE','TRAIN_SUBMIT') AND version > 0", name='ck_reviewed_events_action'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_reviewed_events_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['dataset_id', 'store_id'], ['ml_reviewed_datasets.id', 'ml_reviewed_datasets.store_id'], name='fk_reviewed_events_dataset', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_id', 'version', name='uq_reviewed_events_version'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('ml_reviewed_dataset_products',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('dataset_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('unit', sa.String(length=32), nullable=False),
    sa.Column('identity_evidence_reference', sa.String(length=500), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['dataset_id', 'store_id'], ['ml_reviewed_datasets.id', 'ml_reviewed_datasets.store_id'], name='fk_reviewed_products_dataset', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_reviewed_products_native', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_id', 'product_id', name='uq_reviewed_products_identity'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('ml_reviewed_dataset_sources',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('dataset_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=False),
    sa.Column('source_version', sa.Integer(), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['dataset_id', 'store_id'], ['ml_reviewed_datasets.id', 'ml_reviewed_datasets.store_id'], name='fk_reviewed_sources_dataset', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['source_id', 'store_id'], ['sales_source_registry.id', 'sales_source_registry.store_id'], name='fk_reviewed_sources_native', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_id', 'source_id', name='uq_reviewed_sources_identity'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('ml_reviewed_dataset_training_links',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('dataset_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('training_run_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('approved_version', sa.Integer(), nullable=False),
    sa.Column('manifest_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint('approved_version > 1', name='ck_reviewed_training_links_approval'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_reviewed_training_links_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['dataset_id', 'store_id'], ['ml_reviewed_datasets.id', 'ml_reviewed_datasets.store_id'], name='fk_reviewed_training_links_dataset', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['training_run_id', 'store_id'], ['ml_training_runs.id', 'ml_training_runs.store_id'], name='fk_reviewed_training_links_run', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('training_run_id', name='uq_reviewed_training_links_run'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.drop_constraint('ck_ml_runs_dataset', 'ml_training_runs', type_='check')
    op.create_check_constraint('ck_ml_runs_dataset', 'ml_training_runs', "dataset_type IN ('favorita','store_history','reviewed_sales')")
    op.drop_constraint('ck_ml_models_dataset', 'ml_model_versions', type_='check')
    op.create_check_constraint('ck_ml_models_dataset', 'ml_model_versions', "dataset_type IN ('favorita','store_history','reviewed_sales')")



def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Reviewed lineage downgrade requires live empty-table and origin safety checks.")
    bind = op.get_bind()
    for table_name in NEW_TABLES:
        if bind.scalar(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")):
            raise RuntimeError("Reviewed lineage or audit exists; downgrade would destroy evidence.")
    for table_name in ["ml_training_runs", "ml_model_versions"]:
        if bind.scalar(sa.text(f"SELECT 1 FROM {table_name} WHERE dataset_type = 'reviewed_sales' LIMIT 1")):
            raise RuntimeError("Reviewed training/model lineage exists; the origin cannot be removed.")
    op.drop_constraint("ck_ml_models_dataset", "ml_model_versions", type_="check")
    op.create_check_constraint("ck_ml_models_dataset", "ml_model_versions", "dataset_type IN ('favorita','store_history')")
    op.drop_constraint("ck_ml_runs_dataset", "ml_training_runs", type_="check")
    op.create_check_constraint("ck_ml_runs_dataset", "ml_training_runs", "dataset_type IN ('favorita','store_history')")
    op.drop_table('ml_reviewed_dataset_training_links')
    op.drop_table('ml_reviewed_dataset_sources')
    op.drop_table('ml_reviewed_dataset_products')
    op.drop_table('ml_reviewed_dataset_events')
    op.drop_table('ml_reviewed_dataset_blocks')
    op.drop_table('ml_reviewed_datasets')
    op.drop_table('ml_reviewed_dataset_write_intents')
