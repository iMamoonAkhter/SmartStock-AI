"""cash_pos_and_audited_returns

Revision ID: 20261107_01
Revises: 20261102_02
Create Date: 2026-11-07 17:32:14.321549
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = '20261107_01'
down_revision: str | Sequence[str] | None = '20261102_02'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = {'pos_sales', 'pos_sale_items', 'pos_sale_batch_allocations',
              'pos_returns', 'pos_return_items', 'pos_return_allocations'}


def upgrade() -> None:
    # MySQL DDL auto-commits: reject unexpected names/legacy POS rows before
    # any additive DDL. Existing business values are never rewritten.
    if not context.is_offline_mode():
        bind = op.get_bind()
        inspector = sa.inspect(bind)
        if NEW_TABLES & set(inspector.get_table_names()):
            raise RuntimeError('Unexpected POS tables exist; inspect schema before continuing.')
        columns = {column['name'] for column in inspector.get_columns('stock_movements')}
        if columns & {'pos_sale_allocation_id', 'pos_return_allocation_id'}:
            raise RuntimeError('Unexpected POS ledger columns exist; inspect schema before continuing.')
        if bind.scalar(sa.text("SELECT 1 FROM stock_movements WHERE movement_type IN ('SALE','RETURN') LIMIT 1")):
            raise RuntimeError('Legacy POS movement types exist without reviewed lineage; manual review required.')
    op.create_table('pos_sales',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('receipt_number', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('payload_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('created_by_name', sa.String(length=150), nullable=False),
    sa.Column('store_name', sa.String(length=150), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('source_kind', sa.String(length=24), nullable=False),
    sa.Column('business_date', sa.Date(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('payment_method', sa.String(length=16), nullable=False),
    sa.Column('subtotal', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('tax', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('cash_tendered', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('cash_change', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('receipt_snapshot', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("status = 'COMPLETED' AND source_kind = 'POS_LIVE' AND payment_method = 'CASH' AND currency = 'PKR'", name='ck_pos_sales_policy'),
    sa.CheckConstraint('subtotal >= 0 AND tax = 0 AND total = subtotal AND cash_tendered >= total AND cash_change = cash_tendered - total', name='ck_pos_sales_amounts'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_pos_sales_actor_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_pos_sales_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_pos_sales_id_store'),
    sa.UniqueConstraint('store_id', 'idempotency_key', name='uq_pos_sales_key'),
    sa.UniqueConstraint('store_id', 'receipt_number', name='uq_pos_sales_receipt'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_sales_actor_store', 'pos_sales', ['created_by_user_id', 'store_id', 'id'], unique=False)
    op.create_index('ix_pos_sales_store_day', 'pos_sales', ['store_id', 'business_date', 'id'], unique=False)
    op.create_table('pos_returns',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('sale_id', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('payload_hash', sa.String(length=64, collation='utf8mb4_bin'), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('created_by_name', sa.String(length=150), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('business_date', sa.Date(), nullable=False),
    sa.Column('refund_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('payment_method', sa.String(length=16), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("refund_amount >= 0 AND payment_method = 'CASH'", name='ck_pos_returns_cash'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_pos_returns_actor_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['sale_id', 'store_id'], ['pos_sales.id', 'pos_sales.store_id'], name='fk_pos_returns_sale_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'sale_id', name='uq_pos_returns_sale_identity'),
    sa.UniqueConstraint('store_id', 'idempotency_key', name='uq_pos_returns_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_returns_actor_store', 'pos_returns', ['created_by_user_id', 'store_id'], unique=False)
    op.create_index('ix_pos_returns_store_day', 'pos_returns', ['store_id', 'business_date', 'id'], unique=False)
    op.create_table('pos_sale_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('sale_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('product_name', sa.String(length=200), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('barcode', sa.String(length=100), nullable=True),
    sa.Column('unit', sa.String(length=32), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('line_total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.CheckConstraint('quantity > 0 AND unit_price >= 0 AND line_total >= 0 AND position > 0 AND line_total = ROUND(quantity * unit_price, 2)', name='ck_pos_items_values'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_pos_items_product_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['sale_id', 'store_id'], ['pos_sales.id', 'pos_sales.store_id'], name='fk_pos_items_sale_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', name='uq_pos_items_id_store_product'),
    sa.UniqueConstraint('id', 'store_id', 'sale_id', 'product_id', name='uq_pos_items_sale_identity'),
    sa.UniqueConstraint('sale_id', 'position', name='uq_pos_items_position'),
    sa.UniqueConstraint('sale_id', 'product_id', name='uq_pos_items_product'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_items_product_store', 'pos_sale_items', ['product_id', 'store_id'], unique=False)
    op.create_table('pos_return_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('return_id', sa.Integer(), nullable=False),
    sa.Column('sale_id', sa.Integer(), nullable=False),
    sa.Column('sale_item_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('refund_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('restock', sa.Boolean(), nullable=False),
    sa.Column('item_condition', sa.String(length=16), nullable=False),
    sa.CheckConstraint("item_condition IN ('SELLABLE','DAMAGED','EXPIRED','OTHER') AND (restock = 0 OR item_condition = 'SELLABLE')", name='ck_pos_return_items_condition'),
    sa.CheckConstraint('quantity > 0 AND refund_amount >= 0', name='ck_pos_return_items_values'),
    sa.ForeignKeyConstraint(['return_id', 'store_id', 'sale_id'], ['pos_returns.id', 'pos_returns.store_id', 'pos_returns.sale_id'], name='fk_pos_return_items_document', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['sale_item_id', 'store_id', 'sale_id', 'product_id'], ['pos_sale_items.id', 'pos_sale_items.store_id', 'pos_sale_items.sale_id', 'pos_sale_items.product_id'], name='fk_pos_return_items_original', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', 'sale_item_id', name='uq_pos_return_items_identity'),
    sa.UniqueConstraint('return_id', 'sale_item_id', name='uq_pos_return_items_line'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_return_items_original', 'pos_return_items', ['sale_item_id', 'store_id', 'sale_id', 'product_id'], unique=False)
    op.create_table('pos_sale_batch_allocations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('sale_item_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('batch_number', sa.String(length=100), nullable=True),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.CheckConstraint('quantity > 0', name='ck_pos_alloc_quantity'),
    sa.ForeignKeyConstraint(['batch_id', 'store_id', 'product_id'], ['inventory_batches.id', 'inventory_batches.store_id', 'inventory_batches.product_id'], name='fk_pos_alloc_batch_store_product', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['sale_item_id', 'store_id', 'product_id'], ['pos_sale_items.id', 'pos_sale_items.store_id', 'pos_sale_items.product_id'], name='fk_pos_alloc_item_store_product', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', 'batch_id', 'sale_item_id', name='uq_pos_alloc_return_identity'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', 'batch_id', name='uq_pos_alloc_identity'),
    sa.UniqueConstraint('sale_item_id', 'batch_id', name='uq_pos_alloc_item_batch'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_alloc_batch_store_product', 'pos_sale_batch_allocations', ['batch_id', 'store_id', 'product_id'], unique=False)
    op.create_table('pos_return_allocations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('return_item_id', sa.Integer(), nullable=False),
    sa.Column('sale_item_id', sa.Integer(), nullable=False),
    sa.Column('sale_allocation_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('restocked', sa.Boolean(), nullable=False),
    sa.CheckConstraint('quantity > 0', name='ck_pos_return_alloc_quantity'),
    sa.ForeignKeyConstraint(['return_item_id', 'store_id', 'product_id', 'sale_item_id'], ['pos_return_items.id', 'pos_return_items.store_id', 'pos_return_items.product_id', 'pos_return_items.sale_item_id'], name='fk_pos_return_alloc_item', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['sale_allocation_id', 'store_id', 'product_id', 'batch_id', 'sale_item_id'], ['pos_sale_batch_allocations.id', 'pos_sale_batch_allocations.store_id', 'pos_sale_batch_allocations.product_id', 'pos_sale_batch_allocations.batch_id', 'pos_sale_batch_allocations.sale_item_id'], name='fk_pos_return_alloc_original', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', 'batch_id', name='uq_pos_return_alloc_identity'),
    sa.UniqueConstraint('return_item_id', 'sale_allocation_id', name='uq_pos_return_alloc_original'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_pos_return_alloc_original', 'pos_return_allocations', ['sale_allocation_id', 'store_id', 'product_id', 'batch_id', 'sale_item_id'], unique=False)
    op.add_column('stock_movements', sa.Column('pos_sale_allocation_id', sa.Integer(), nullable=True))
    op.add_column('stock_movements', sa.Column('pos_return_allocation_id', sa.Integer(), nullable=True))
    op.create_unique_constraint('uq_movements_pos_return_allocation', 'stock_movements', ['pos_return_allocation_id'])
    op.create_unique_constraint('uq_movements_pos_sale_allocation', 'stock_movements', ['pos_sale_allocation_id'])
    op.create_foreign_key('fk_movements_pos_return_allocation', 'stock_movements', 'pos_return_allocations', ['pos_return_allocation_id', 'store_id', 'product_id', 'batch_id'], ['id', 'store_id', 'product_id', 'batch_id'], ondelete='RESTRICT')
    op.create_foreign_key('fk_movements_pos_sale_allocation', 'stock_movements', 'pos_sale_batch_allocations', ['pos_sale_allocation_id', 'store_id', 'product_id', 'batch_id'], ['id', 'store_id', 'product_id', 'batch_id'], ondelete='RESTRICT')
    op.create_check_constraint('ck_movements_pos_lineage', 'stock_movements',
        "(movement_type = 'SALE' AND quantity_change < 0 AND pos_sale_allocation_id IS NOT NULL AND pos_return_allocation_id IS NULL AND batch_id IS NOT NULL AND created_by_user_id IS NOT NULL AND reference_type IS NOT NULL AND reference_type = 'POS_SALE' AND reference_id IS NOT NULL) OR "
        "(movement_type = 'RETURN' AND quantity_change > 0 AND pos_return_allocation_id IS NOT NULL AND pos_sale_allocation_id IS NULL AND batch_id IS NOT NULL AND created_by_user_id IS NOT NULL AND reference_type IS NOT NULL AND reference_type = 'POS_RETURN' AND reference_id IS NOT NULL) OR "
        "(movement_type NOT IN ('SALE','RETURN') AND pos_sale_allocation_id IS NULL AND pos_return_allocation_id IS NULL)")


def downgrade() -> None:
    # Never remove finalized financial or inventory audit evidence.
    if not context.is_offline_mode():
        bind = op.get_bind()
        for table in sorted(NEW_TABLES):
            if bind.scalar(sa.text(f'SELECT 1 FROM {table} LIMIT 1')):
                raise RuntimeError('POS documents exist; downgrade refused to preserve audit evidence.')
        if bind.scalar(sa.text('SELECT 1 FROM stock_movements WHERE pos_sale_allocation_id IS NOT NULL OR pos_return_allocation_id IS NOT NULL LIMIT 1')):
            raise RuntimeError('POS ledger references exist; downgrade refused.')
    op.drop_constraint('ck_movements_pos_lineage', 'stock_movements', type_='check')
    op.drop_constraint('fk_movements_pos_sale_allocation', 'stock_movements', type_='foreignkey')
    op.drop_constraint('fk_movements_pos_return_allocation', 'stock_movements', type_='foreignkey')
    op.drop_constraint('uq_movements_pos_sale_allocation', 'stock_movements', type_='unique')
    op.drop_constraint('uq_movements_pos_return_allocation', 'stock_movements', type_='unique')
    op.drop_column('stock_movements', 'pos_return_allocation_id')
    op.drop_column('stock_movements', 'pos_sale_allocation_id')
    op.drop_index('ix_pos_return_alloc_original', table_name='pos_return_allocations')
    op.drop_table('pos_return_allocations')
    op.drop_index('ix_pos_alloc_batch_store_product', table_name='pos_sale_batch_allocations')
    op.drop_table('pos_sale_batch_allocations')
    op.drop_index('ix_pos_return_items_original', table_name='pos_return_items')
    op.drop_table('pos_return_items')
    op.drop_index('ix_pos_items_product_store', table_name='pos_sale_items')
    op.drop_table('pos_sale_items')
    op.drop_index('ix_pos_returns_store_day', table_name='pos_returns')
    op.drop_index('ix_pos_returns_actor_store', table_name='pos_returns')
    op.drop_table('pos_returns')
    op.drop_index('ix_pos_sales_store_day', table_name='pos_sales')
    op.drop_index('ix_pos_sales_actor_store', table_name='pos_sales')
    op.drop_table('pos_sales')
