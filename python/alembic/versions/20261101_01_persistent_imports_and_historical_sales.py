"""persistent_imports_and_historical_sales

Revision ID: 20261101_01
Revises: 20261031_01
Create Date: 2026-11-01 18:21:06.050533
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = '20261101_01'
down_revision: str | Sequence[str] | None = '20261031_01'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # MySQL DDL auto-commits: refuse unexpected names before any additive DDL.
    if not context.is_offline_mode():
        existing = set(sa.inspect(op.get_bind()).get_table_names())
        if existing & {'dataset_imports', 'dataset_import_rows', 'dataset_import_errors', 'import_column_mappings', 'historical_sales'}:
            raise RuntimeError('Import tables already exist; inspect the schema before continuing.')
    op.create_table('dataset_imports',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('import_type', sa.String(length=16), nullable=False),
    sa.Column('original_filename', sa.String(length=255), nullable=False),
    sa.Column('file_checksum', sa.String(length=64), nullable=False),
    sa.Column('source_system', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('total_rows', sa.Integer(), nullable=False),
    sa.Column('valid_rows', sa.Integer(), nullable=False),
    sa.Column('invalid_rows', sa.Integer(), nullable=False),
    sa.Column('duplicate_rows', sa.Integer(), nullable=False),
    sa.Column('unresolved_rows', sa.Integer(), nullable=False),
    sa.Column('create_rows', sa.Integer(), nullable=False),
    sa.Column('update_rows', sa.Integer(), nullable=False),
    sa.Column('skipped_rows', sa.Integer(), nullable=False),
    sa.Column('imported_rows', sa.Integer(), nullable=False),
    sa.Column('revision', sa.Integer(), nullable=False),
    sa.Column('columns', sa.JSON(), nullable=False),
    sa.Column('configuration', sa.JSON(), nullable=False),
    sa.Column('preview_hash', sa.String(length=64), nullable=False),
    sa.Column('duplicate_of', sa.Integer(), nullable=True),
    sa.Column('partial', sa.Boolean(), nullable=False),
    sa.Column('warnings', sa.JSON(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(), nullable=True),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.Column('error_summary', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("import_type IN ('products','suppliers','sales')", name='ck_imports_type'),
    sa.CheckConstraint("status IN ('UPLOADED','VALIDATING','READY','IMPORTING','COMPLETED','FAILED','CANCELLED')", name='ck_imports_status'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_imports_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['duplicate_of', 'store_id'], ['dataset_imports.id', 'dataset_imports.store_id'], name='fk_imports_duplicate_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_imports_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_imports_id_store'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_imports_store_checksum', 'dataset_imports', ['store_id', 'import_type', 'file_checksum'], unique=False)
    op.create_index('ix_imports_store_created', 'dataset_imports', ['store_id', 'created_at'], unique=False)
    op.create_table('import_column_mappings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('import_type', sa.String(length=16), nullable=False),
    sa.Column('columns', sa.JSON(), nullable=False),
    sa.Column('date_format', sa.String(length=8), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_import_mappings_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_import_mappings_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'import_type', 'name', name='uq_import_mappings_store_name'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('dataset_import_errors',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('dataset_import_id', sa.Integer(), nullable=False),
    sa.Column('row_number', sa.Integer(), nullable=False),
    sa.Column('field', sa.String(length=100), nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('message', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['dataset_import_id', 'store_id'], ['dataset_imports.id', 'dataset_imports.store_id'], name='fk_import_errors_import_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_import_errors_store_row', 'dataset_import_errors', ['store_id', 'dataset_import_id', 'row_number'], unique=False)
    op.create_table('dataset_import_rows',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('dataset_import_id', sa.Integer(), nullable=False),
    sa.Column('row_number', sa.Integer(), nullable=False),
    sa.Column('original', sa.JSON(), nullable=False),
    sa.Column('normalized', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('errors', sa.JSON(), nullable=False),
    sa.Column('unresolved_category', sa.String(length=150), nullable=True),
    sa.Column('unresolved_product', sa.String(length=255), nullable=True),
    sa.ForeignKeyConstraint(['dataset_import_id', 'store_id'], ['dataset_imports.id', 'dataset_imports.store_id'], name='fk_import_rows_import_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dataset_import_id', 'row_number', name='uq_import_rows_number'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_import_rows_store_status', 'dataset_import_rows', ['store_id', 'dataset_import_id', 'status'], unique=False)
    op.create_table('historical_sales',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('sale_date', sa.Date(), nullable=False),
    sa.Column('invoice_number', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('line_number', sa.String(length=32, collation='utf8mb4_bin'), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('discount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('promotion_active', sa.Boolean(), nullable=False),
    sa.Column('source_system', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=False),
    sa.Column('dataset_import_id', sa.Integer(), nullable=False),
    sa.Column('source_row_number', sa.Integer(), nullable=False),
    sa.Column('value_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint('quantity > 0', name='ck_sales_positive_quantity'),
    sa.CheckConstraint('unit_price >= 0 AND discount >= 0 AND discount <= quantity * unit_price', name='ck_sales_money'),
    sa.ForeignKeyConstraint(['dataset_import_id', 'store_id'], ['dataset_imports.id', 'dataset_imports.store_id'], name='fk_sales_import_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_sales_product_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'source_system', 'invoice_number', 'line_number', name='uq_sales_source_line'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_sales_import_store', 'historical_sales', ['dataset_import_id', 'store_id'], unique=False)
    op.create_index('ix_sales_product_store', 'historical_sales', ['product_id', 'store_id'], unique=False)
    op.create_index('ix_sales_store_date_product', 'historical_sales', ['store_id', 'sale_date', 'product_id'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # Refuse to erase persisted provenance or administrator mapping templates.
    if not context.is_offline_mode():
        for name in ('historical_sales', 'dataset_import_rows', 'dataset_import_errors', 'import_column_mappings', 'dataset_imports'):
            if op.get_bind().scalar(sa.text(f'SELECT 1 FROM {name} LIMIT 1')):
                raise RuntimeError('Import data exists; downgrade refused to preserve history.')
    op.drop_index('ix_sales_store_date_product', table_name='historical_sales')
    op.drop_index('ix_sales_product_store', table_name='historical_sales')
    op.drop_index('ix_sales_import_store', table_name='historical_sales')
    op.drop_table('historical_sales')
    op.drop_index('ix_import_rows_store_status', table_name='dataset_import_rows')
    op.drop_table('dataset_import_rows')
    op.drop_index('ix_import_errors_store_row', table_name='dataset_import_errors')
    op.drop_table('dataset_import_errors')
    op.drop_table('import_column_mappings')
    op.drop_index('ix_imports_store_created', table_name='dataset_imports')
    op.drop_index('ix_imports_store_checksum', table_name='dataset_imports')
    op.drop_table('dataset_imports')
    # ### end Alembic commands ###
