"""inventory_receipts_and_adjustments

Revision ID: 20261031_01
Revises: 20261030_01
Create Date: 2026-10-31 14:48:06.882876
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = '20261031_01'
down_revision: str | Sequence[str] | None = '20261030_01'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # MySQL DDL auto-commits. Check every new name before any additive DDL.
    # Existing identity, catalog, batch and ledger tables are never altered.
    if not context.is_offline_mode():
        existing = set(sa.inspect(op.get_bind()).get_table_names())
        if existing & {'stock_receipts', 'stock_receipt_items', 'stock_adjustments'}:
            raise RuntimeError('Inventory document tables already exist; inspect the schema before continuing.')
    op.create_table('stock_receipts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('supplier_id', sa.Integer(), nullable=False),
    sa.Column('supplier_name', sa.String(length=150), nullable=False),
    sa.Column('supplier_invoice_number', sa.String(length=128), nullable=True),
    sa.Column('received_at', sa.DateTime(), nullable=False),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('created_by_name', sa.String(length=150), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('payload_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_receipts_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_receipts_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['supplier_id', 'store_id'], ['suppliers.id', 'suppliers.store_id'], name='fk_receipts_supplier_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_receipts_id_store'),
    sa.UniqueConstraint('store_id', 'idempotency_key', name='uq_receipts_store_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_receipts_creator_store', 'stock_receipts', ['created_by_user_id', 'store_id'], unique=False)
    op.create_index('ix_receipts_store_received', 'stock_receipts', ['store_id', 'received_at'], unique=False)
    op.create_index('ix_receipts_supplier_store', 'stock_receipts', ['supplier_id', 'store_id'], unique=False)
    op.create_table('stock_receipt_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('receipt_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('product_name', sa.String(length=200), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('batch_number', sa.String(length=100), nullable=False),
    sa.Column('quantity_received', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('purchase_cost', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.CheckConstraint('purchase_cost >= 0', name='ck_receipt_items_cost'),
    sa.CheckConstraint('quantity_received > 0', name='ck_receipt_items_quantity'),
    sa.ForeignKeyConstraint(['batch_id', 'store_id', 'product_id'], ['inventory_batches.id', 'inventory_batches.store_id', 'inventory_batches.product_id'], name='fk_receipt_items_batch_store_product', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_receipt_items_product_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['receipt_id', 'store_id'], ['stock_receipts.id', 'stock_receipts.store_id'], name='fk_receipt_items_receipt_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('batch_id', name='uq_receipt_items_batch'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_receipt_items_batch_store_product', 'stock_receipt_items', ['batch_id', 'store_id', 'product_id'], unique=False)
    op.create_index('ix_receipt_items_product_store', 'stock_receipt_items', ['product_id', 'store_id'], unique=False)
    op.create_index('ix_receipt_items_receipt_store', 'stock_receipt_items', ['receipt_id', 'store_id'], unique=False)
    op.create_table('stock_adjustments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('product_name', sa.String(length=200), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('movement_type', sa.String(length=32), nullable=False),
    sa.Column('quantity_change', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('reference_note', sa.String(length=500), nullable=True),
    sa.Column('batch_id', sa.Integer(), nullable=True),
    sa.Column('batch_number', sa.String(length=100), nullable=True),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('correction_of_movement_id', sa.Integer(), nullable=True),
    sa.Column('created_by_user_id', sa.Integer(), nullable=False),
    sa.Column('created_by_name', sa.String(length=150), nullable=False),
    sa.Column('idempotency_key', sa.String(length=128, collation='utf8mb4_bin'), nullable=False),
    sa.Column('payload_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint("(movement_type = 'ADJUSTMENT_IN' AND quantity_change > 0) OR (movement_type <> 'ADJUSTMENT_IN' AND quantity_change < 0)", name='ck_adjustments_direction'),
    sa.CheckConstraint("movement_type IN ('ADJUSTMENT_IN', 'ADJUSTMENT_OUT', 'DAMAGE', 'EXPIRY_DISPOSAL')", name='ck_adjustments_type'),
    sa.CheckConstraint('quantity_change <> 0', name='ck_adjustments_quantity'),
    sa.ForeignKeyConstraint(['batch_id', 'store_id', 'product_id'], ['inventory_batches.id', 'inventory_batches.store_id', 'inventory_batches.product_id'], name='fk_adjustments_batch_store_product', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['correction_of_movement_id'], ['stock_movements.id'], name='fk_adjustments_original_movement', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_adjustments_creator_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_adjustments_product_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_adjustments_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('store_id', 'correction_of_movement_id', name='uq_adjustments_store_correction'),
    sa.UniqueConstraint('store_id', 'idempotency_key', name='uq_adjustments_store_key'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_adjustments_batch_store_product', 'stock_adjustments', ['batch_id', 'store_id', 'product_id'], unique=False)
    op.create_index('ix_adjustments_creator_store', 'stock_adjustments', ['created_by_user_id', 'store_id'], unique=False)
    op.create_index('ix_adjustments_product_store', 'stock_adjustments', ['product_id', 'store_id'], unique=False)
    op.create_index('ix_adjustments_store_created', 'stock_adjustments', ['store_id', 'created_at'], unique=False)


def downgrade() -> None:
    # Never silently remove audit documents. An operator must archive/review
    # real data before considering a destructive downgrade.
    if not context.is_offline_mode():
        connection = op.get_bind()
        for name in ('stock_receipt_items', 'stock_adjustments', 'stock_receipts'):
            if connection.scalar(sa.text(f'SELECT 1 FROM {name} LIMIT 1')):
                raise RuntimeError('Inventory documents exist; downgrade refused to preserve audit data.')
    op.drop_index('ix_adjustments_store_created', table_name='stock_adjustments')
    op.drop_index('ix_adjustments_product_store', table_name='stock_adjustments')
    op.drop_index('ix_adjustments_creator_store', table_name='stock_adjustments')
    op.drop_index('ix_adjustments_batch_store_product', table_name='stock_adjustments')
    op.drop_table('stock_adjustments')
    op.drop_index('ix_receipt_items_receipt_store', table_name='stock_receipt_items')
    op.drop_index('ix_receipt_items_product_store', table_name='stock_receipt_items')
    op.drop_index('ix_receipt_items_batch_store_product', table_name='stock_receipt_items')
    op.drop_table('stock_receipt_items')
    op.drop_index('ix_receipts_supplier_store', table_name='stock_receipts')
    op.drop_index('ix_receipts_store_received', table_name='stock_receipts')
    op.drop_index('ix_receipts_creator_store', table_name='stock_receipts')
    op.drop_table('stock_receipts')
