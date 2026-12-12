"""initial store aware schema

Revision ID: 20261030_01
Revises: 
Create Date: 2026-10-30 23:17:27.147501
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import context, op

revision: str = '20261030_01'
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # MySQL DDL auto-commits. Refuse a collision before creating any tables;
    # never autogenerate an initial migration over an existing business schema.
    if not context.is_offline_mode():
        existing = set(sa.inspect(op.get_bind()).get_table_names()) - {"alembic_version"}
        if existing:
            raise RuntimeError(
                "Initial migration requires an empty business schema. "
                "Existing tables were found; inspect them before continuing."
            )
    # Reviewed additive initial schema; no pre-existing data is changed.
    op.create_table('stores',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('address', sa.Text(), nullable=True),
    sa.Column('phone', sa.String(length=32), nullable=True),
    sa.Column('timezone', sa.String(length=64), server_default='Asia/Karachi', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', name='uq_stores_code'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('full_name', sa.String(length=150), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('last_login_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email', name='uq_users_email'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('categories',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_categories_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_categories_id_store'),
    sa.UniqueConstraint('store_id', 'name', name='uq_categories_store_name'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('store_memberships',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('role', sa.Enum('ADMIN', 'CASHIER', name='membership_role'), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_memberships_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_memberships_user', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'store_id', name='uq_memberships_user_store'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_memberships_store_role', 'store_memberships', ['store_id', 'role'], unique=False)
    op.create_table('suppliers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('phone', sa.String(length=32), nullable=True),
    sa.Column('email', sa.String(length=254), nullable=True),
    sa.Column('address', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_suppliers_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_suppliers_id_store'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_suppliers_store_name', 'suppliers', ['store_id', 'name'], unique=False)
    op.create_table('products',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=False),
    sa.Column('sku', sa.String(length=100), nullable=False),
    sa.Column('barcode', sa.String(length=100), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('purchase_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('selling_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('minimum_stock', sa.Numeric(precision=14, scale=3), server_default='0', nullable=False),
    sa.Column('unit', sa.String(length=32), server_default='unit', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint('minimum_stock >= 0', name='ck_products_minimum_stock'),
    sa.CheckConstraint('purchase_price >= 0', name='ck_products_purchase_price'),
    sa.CheckConstraint('selling_price >= 0', name='ck_products_selling_price'),
    sa.ForeignKeyConstraint(['category_id', 'store_id'], ['categories.id', 'categories.store_id'], name='fk_products_category_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_products_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', name='uq_products_id_store'),
    sa.UniqueConstraint('store_id', 'barcode', name='uq_products_store_barcode'),
    sa.UniqueConstraint('store_id', 'sku', name='uq_products_store_sku'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_products_category_store', 'products', ['category_id', 'store_id'], unique=False)
    op.create_index('ix_products_store_name', 'products', ['store_id', 'name'], unique=False)
    op.create_table('inventory_batches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('supplier_id', sa.Integer(), nullable=True),
    sa.Column('batch_number', sa.String(length=100), nullable=True),
    sa.Column('received_quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('remaining_quantity', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint('received_quantity >= 0', name='ck_batches_received_quantity'),
    sa.CheckConstraint('remaining_quantity >= 0 AND remaining_quantity <= received_quantity', name='ck_batches_remaining_quantity'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_batches_product_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_batches_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['supplier_id', 'store_id'], ['suppliers.id', 'suppliers.store_id'], name='fk_batches_supplier_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('id', 'store_id', 'product_id', name='uq_batches_id_store_product'),
    sa.UniqueConstraint('id', 'store_id', name='uq_batches_id_store'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_batches_product_store', 'inventory_batches', ['product_id', 'store_id'], unique=False)
    op.create_index('ix_batches_store_expiry', 'inventory_batches', ['store_id', 'expiry_date'], unique=False)
    op.create_index('ix_batches_supplier_store', 'inventory_batches', ['supplier_id', 'store_id'], unique=False)
    op.create_table('stock_movements',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('store_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=True),
    sa.Column('movement_type', sa.String(length=32), nullable=False),
    sa.Column('quantity_change', sa.Numeric(precision=14, scale=3), nullable=False),
    sa.Column('reference_type', sa.String(length=64), nullable=True),
    sa.Column('reference_id', sa.String(length=128), nullable=True),
    sa.Column('created_by_user_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(UTC_TIMESTAMP())'), nullable=False),
    sa.CheckConstraint('quantity_change <> 0', name='ck_movements_quantity_nonzero'),
    sa.ForeignKeyConstraint(['batch_id', 'store_id', 'product_id'], ['inventory_batches.id', 'inventory_batches.store_id', 'inventory_batches.product_id'], name='fk_movements_batch_store_product', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['created_by_user_id', 'store_id'], ['store_memberships.user_id', 'store_memberships.store_id'], name='fk_movements_creator_membership', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['product_id', 'store_id'], ['products.id', 'products.store_id'], name='fk_movements_product_store', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['store_id'], ['stores.id'], name='fk_movements_store', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_0900_ai_ci',
    mysql_engine='InnoDB'
    )
    op.create_index('ix_movements_batch_store_product', 'stock_movements', ['batch_id', 'store_id', 'product_id'], unique=False)
    op.create_index('ix_movements_creator_store', 'stock_movements', ['created_by_user_id', 'store_id'], unique=False)
    op.create_index('ix_movements_product_store', 'stock_movements', ['product_id', 'store_id'], unique=False)
    op.create_index('ix_movements_store_created', 'stock_movements', ['store_id', 'created_at'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_movements_store_created', table_name='stock_movements')
    op.drop_index('ix_movements_product_store', table_name='stock_movements')
    op.drop_index('ix_movements_creator_store', table_name='stock_movements')
    op.drop_index('ix_movements_batch_store_product', table_name='stock_movements')
    op.drop_table('stock_movements')
    op.drop_index('ix_batches_supplier_store', table_name='inventory_batches')
    op.drop_index('ix_batches_store_expiry', table_name='inventory_batches')
    op.drop_index('ix_batches_product_store', table_name='inventory_batches')
    op.drop_table('inventory_batches')
    op.drop_index('ix_products_store_name', table_name='products')
    op.drop_index('ix_products_category_store', table_name='products')
    op.drop_table('products')
    op.drop_index('ix_suppliers_store_name', table_name='suppliers')
    op.drop_table('suppliers')
    op.drop_index('ix_memberships_store_role', table_name='store_memberships')
    op.drop_table('store_memberships')
    op.drop_table('categories')
    op.drop_table('users')
    op.drop_table('stores')
    # ### end Alembic commands ###
