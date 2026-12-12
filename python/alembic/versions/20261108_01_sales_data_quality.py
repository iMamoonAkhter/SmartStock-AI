"""Audited sales-source quality metadata; no operational facts rewritten.

Revision ID: 20261108_01
Revises: 20261107_01
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = "20261108_01"
down_revision: str | Sequence[str] | None = "20261107_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ['sales_day_coverage', 'sales_day_coverage_events', 'sales_overlap_cases', 'sales_overlap_resolutions', 'sales_quality_write_intents', 'sales_source_events', 'sales_source_registry', 'sales_training_preview_snapshots']


def upgrade() -> None:
    if not context.is_offline_mode():
        inspector = sa.inspect(op.get_bind())
        if set(NEW_TABLES) & set(inspector.get_table_names()):
            raise RuntimeError("Unexpected quality tables exist; inspect schema before continuing.")
        if any(item["name"] == "uq_sales_id_store_product" for item in inspector.get_unique_constraints("historical_sales")):
            raise RuntimeError("Unexpected quality support key exists; inspect schema before continuing.")

    op.create_unique_constraint('uq_sales_id_store_product', 'historical_sales', ['id', 'store_id', 'product_id'])
    op.create_table('sales_day_coverage',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('local_date', sa.Date(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('source_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('policy_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("status IN ('UNKNOWN','INCOMPLETE','VERIFIED_COMPLETE','REOPENED') AND version > 0", name='ck_dq_days_status'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_days_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_dq_days_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_dq_days_id_store'),
    sa.UniqueConstraint('store_id', 'local_date', name='uq_dq_days_store_date'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('sales_quality_write_intents',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('operation', sa.String(length=100), nullable=False),
    sa.Column('payload_hash', sa.String(length=64), nullable=False),
    sa.Column('result', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_intents_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_dq_intents_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'idempotency_key', name='uq_dq_intents_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('sales_source_registry',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('source_system', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=False),
    sa.Column('label', sa.String(length=150), nullable=False),
    sa.Column('classification', sa.String(length=24), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('required_daily', sa.Boolean(), nullable=False),
    sa.Column('scope', sa.String(length=200), nullable=False),
    sa.Column('invoice_namespace', sa.String(length=32), nullable=False),
    sa.Column('verification_reference', sa.String(length=500), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("invoice_namespace IN ('UNMAPPED','SMARTSTOCK_RECEIPT')", name='ck_dq_sources_namespace'),
    sa.CheckConstraint("source_kind IN ('POS_LIVE','IMPORTED_HISTORY') AND classification IN ('TEST','UNVERIFIED','VERIFIED_REAL') AND version > 0", name='ck_dq_sources_policy'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_sources_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_dq_sources_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_dq_sources_id_store'),
    sa.UniqueConstraint('store_id', 'source_system', name='uq_dq_sources_identity'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_dq_sources_store_enabled', 'sales_source_registry', ['store_id', 'enabled'], unique=False)
    op.create_table('sales_training_preview_snapshots',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('date_from', sa.Date(), nullable=False),
    sa.Column('date_to', sa.Date(), nullable=False),
    sa.Column('source_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('policy_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('checksum', sa.String(length=64), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_previews_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_dq_previews_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_dq_previews_store_created', 'sales_training_preview_snapshots', ['store_id', 'created_at'], unique=False)
    op.create_table('sales_day_coverage_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('coverage_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_day_events_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['coverage_id', 'store_id'], ['sales_day_coverage.id', 'sales_day_coverage.store_id'], name='fk_dq_day_events_day', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('coverage_id', 'version', name='uq_dq_day_events_version'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('sales_source_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=24), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_source_events_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['source_id', 'store_id'], ['sales_source_registry.id', 'sales_source_registry.store_id'], name='fk_dq_source_events_source', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('source_id', 'version', name='uq_dq_source_events_version'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('sales_overlap_cases',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('case_key', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('historical_sale_id', sa.Integer(), nullable=False),
    sa.Column('pos_item_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('local_date', sa.Date(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('category', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("status IN ('OPEN','RESOLVED') AND version > 0", name='ck_dq_cases_status'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_cases_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['historical_sale_id', 'store_id', 'product_id'], ['historical_sales.id', 'historical_sales.store_id', 'historical_sales.product_id'], name='fk_dq_cases_import', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['pos_item_id', 'store_id', 'product_id'], ['pos_sale_items.id', 'pos_sale_items.store_id', 'pos_sale_items.product_id'], name='fk_dq_cases_pos', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_dq_cases_id_store'),
    sa.UniqueConstraint('store_id', 'case_key', name='uq_dq_cases_key'),
    sa.UniqueConstraint('store_id', 'historical_sale_id', 'pos_item_id', name='uq_dq_cases_pair'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_dq_cases_store_day', 'sales_overlap_cases', ['store_id', 'local_date', 'status'], unique=False)
    op.create_table('sales_overlap_resolutions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('case_id', sa.Integer(), nullable=False),
    sa.Column('actor_user_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('decision', sa.String(length=40), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('evidence_reference', sa.String(length=500), nullable=False),
    sa.Column('snapshot', sa.JSON(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("decision IN ('DISTINCT','DUPLICATE_EXCLUDE_IMPORTED','DUPLICATE_EXCLUDE_POS','EXCLUDE_BOTH')", name='ck_dq_resolutions_decision'),
    sa.ForeignKeyConstraint(['actor_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_dq_resolutions_actor', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['case_id', 'store_id'], ['sales_overlap_cases.id', 'sales_overlap_cases.store_id'], name='fk_dq_resolutions_case', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('case_id', 'version', name='uq_dq_resolutions_version'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )


def downgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError("Quality downgrade requires a live empty-table safety check.")
    bind = op.get_bind()
    for table_name in NEW_TABLES:
        if bind.scalar(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")):
            raise RuntimeError("Quality audit or preview rows exist. Downgrade would destroy evidence.")
    op.drop_table('sales_overlap_resolutions')
    op.drop_table('sales_overlap_cases')
    op.drop_table('sales_source_events')
    op.drop_table('sales_day_coverage_events')
    op.drop_table('sales_training_preview_snapshots')
    op.drop_table('sales_source_registry')
    op.drop_table('sales_quality_write_intents')
    op.drop_table('sales_day_coverage')
    op.drop_constraint("uq_sales_id_store_product", "historical_sales", type_="unique")
