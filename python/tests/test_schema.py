"""Real MySQL schema checks; temporary rows are rolled back, never reset."""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, configure_mappers

from app.core.config import get_settings
from app.core.database import Base, get_database_engine
from app.models import (
    Category,
    InventoryBatch,
    Product,
    Role,
    StockMovement,
    Store,
    StoreMembership,
    Supplier,
    User,
)
from app.models.common import utc_now

EXPECTED_TABLES = {
    "stores", "users", "store_memberships", "categories", "suppliers",
    "products", "inventory_batches", "stock_movements",
    "stock_receipts", "stock_receipt_items", "stock_adjustments",
    "dataset_imports", "dataset_import_rows", "dataset_import_errors",
    "import_column_mappings", "historical_sales",
    "ml_training_runs", "ml_model_versions", "ml_evaluation_results",
    "ml_model_releases", "ml_model_activation_events", "ml_forecast_runs",
    "ml_forecast_points", "ml_reorder_assessments",
    "pos_sales", "pos_sale_items", "pos_sale_batch_allocations",
    "pos_returns", "pos_return_items", "pos_return_allocations",
    "sales_source_registry", "sales_source_events", "sales_day_coverage",
    "sales_day_coverage_events", "sales_overlap_cases",
    "sales_overlap_resolutions", "sales_training_preview_snapshots",
    "sales_quality_write_intents",
    "ml_reviewed_datasets", "ml_reviewed_dataset_sources",
    "ml_reviewed_dataset_products", "ml_reviewed_dataset_blocks",
    "ml_reviewed_dataset_events", "ml_reviewed_dataset_write_intents",
    "ml_reviewed_dataset_training_links",
}


def test_model_metadata_is_complete_and_relationships_are_valid():
    configure_mappers()
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert set(Role) == {Role.ADMIN, Role.CASHIER}
    assert Product.__table__.c.purchase_price.type.precision == 12
    assert Product.__table__.c.purchase_price.type.scale == 2
    assert StockMovement.__table__.c.quantity_change.type.scale == 3


@pytest.fixture
def schema_connection():
    if get_settings().database_url is None:
        pytest.skip("DATABASE_URL is not configured; configure MySQL to run integration tests")
    try:
        connection = get_database_engine().connect()
    except OperationalError as error:
        if getattr(error.orig, "args", (None,))[0] == 2003:
            pytest.skip("MySQL is unreachable at the configured local endpoint")
        raise
    try:
        tables = set(inspect(connection).get_table_names())
        assert EXPECTED_TABLES <= tables, "Run python -m alembic upgrade head before schema tests"
        connection.rollback()  # introspection opened an implicit transaction
        transaction = connection.begin()
        try:
            yield connection
        finally:
            if transaction.is_active:
                transaction.rollback()
    finally:
        connection.close()


@pytest.fixture
def schema_rows(schema_connection):
    token = uuid4().hex
    with Session(bind=schema_connection, join_transaction_mode="create_savepoint") as session:
        store_a = Store(code=f"SCHEMA-A-{token}", name="Schema test A")
        store_b = Store(code=f"SCHEMA-B-{token}", name="Schema test B")
        user = User(full_name="Schema Test", email=f"schema-{token}@example.test", password_hash="not-a-login-credential")
        session.add_all([store_a, store_b, user])
        session.flush()
        membership = StoreMembership(user_id=user.id, store_id=store_a.id, role=Role.ADMIN)
        category_a = Category(store_id=store_a.id, name="Pantry")
        category_b = Category(store_id=store_b.id, name="Pantry")
        supplier_a = Supplier(store_id=store_a.id, name="Local supplier A")
        supplier_b = Supplier(store_id=store_b.id, name="Local supplier B")
        session.add_all([membership, category_a, category_b, supplier_a, supplier_b])
        session.flush()
        product_a = Product(store_id=store_a.id, category_id=category_a.id, sku="SKU-1", name="Test product", purchase_price=Decimal("12.50"), selling_price=Decimal("15.75"))
        product_a2 = Product(store_id=store_a.id, category_id=category_a.id, sku="SKU-2", name="Other product", purchase_price=Decimal("8.00"), selling_price=Decimal("9.00"))
        product_b = Product(store_id=store_b.id, category_id=category_b.id, sku="SKU-1", name="Store B product", purchase_price=Decimal("5.50"), selling_price=Decimal("6.00"))
        session.add_all([product_a, product_a2, product_b])
        session.flush()
        batch = InventoryBatch(store_id=store_a.id, product_id=product_a.id, supplier_id=supplier_a.id, received_quantity=Decimal("10.125"), remaining_quantity=Decimal("8.125"))
        session.add(batch)
        session.flush()
        yield SimpleNamespace(**locals())


def assert_rejected(session, record):
    # MySQL reports CHECK violations as OperationalError (3819), whereas
    # duplicate keys and foreign-key violations use IntegrityError.
    with pytest.raises((IntegrityError, OperationalError)) as caught, session.begin_nested():
        session.add(record)
        session.flush()
    assert caught.value.orig.args[0] in {1062, 1452, 3819}


@pytest.mark.integration
def test_migration_revision_and_database_tables_match(schema_connection):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    expected = ScriptDirectory.from_config(config).get_current_head()
    assert MigrationContext.configure(schema_connection).get_current_revision() == expected
    assert EXPECTED_TABLES <= set(inspect(schema_connection).get_table_names())
    assert len(inspect(schema_connection).get_foreign_keys("stock_movements")) == 6


@pytest.mark.integration
def test_unique_normalized_email_is_global(schema_rows):
    r = schema_rows
    assert_rejected(r.session, User(full_name="Duplicate", email=r.user.email.upper(), password_hash="unusable"))


@pytest.mark.integration
def test_store_code_and_membership_are_unique(schema_rows):
    r = schema_rows
    assert_rejected(r.session, Store(code=r.store_a.code, name="Duplicate"))
    assert_rejected(r.session, StoreMembership(user_id=r.user.id, store_id=r.store_a.id, role=Role.CASHIER))


@pytest.mark.integration
def test_category_names_are_unique_within_store(schema_rows):
    r = schema_rows
    assert r.category_a.name == r.category_b.name
    assert_rejected(r.session, Category(store_id=r.store_a.id, name=r.category_a.name))


@pytest.mark.integration
def test_sku_uniqueness_and_nullable_barcodes(schema_rows):
    r = schema_rows
    assert r.product_a.sku == r.product_b.sku  # permitted across stores
    assert r.product_a.barcode is None and r.product_a2.barcode is None
    assert_rejected(r.session, Product(store_id=r.store_a.id, category_id=r.category_a.id, sku=r.product_a.sku, name="Duplicate", purchase_price=1, selling_price=2))
    r.product_a.barcode = "SCHEMA-BARCODE"
    r.session.flush()
    assert_rejected(r.session, Product(store_id=r.store_a.id, category_id=r.category_a.id, sku="SKU-3", barcode=r.product_a.barcode, name="Duplicate barcode", purchase_price=1, selling_price=2))


@pytest.mark.integration
def test_cross_store_category_is_rejected(schema_rows):
    r = schema_rows
    assert_rejected(r.session, Product(store_id=r.store_a.id, category_id=r.category_b.id, sku="WRONG-CATEGORY", name="Wrong category", purchase_price=1, selling_price=2))


@pytest.mark.integration
@pytest.mark.parametrize("wrong_reference", ["product", "supplier"])
def test_cross_store_batch_references_are_rejected(schema_rows, wrong_reference):
    r = schema_rows
    assert_rejected(r.session, InventoryBatch(
        store_id=r.store_a.id,
        product_id=r.product_b.id if wrong_reference == "product" else r.product_a.id,
        supplier_id=r.supplier_b.id if wrong_reference == "supplier" else r.supplier_a.id,
        received_quantity=10, remaining_quantity=10,
    ))


@pytest.mark.integration
def test_batch_must_match_movement_product_and_store(schema_rows):
    r = schema_rows
    assert_rejected(r.session, StockMovement(store_id=r.store_a.id, product_id=r.product_a2.id, batch_id=r.batch.id, movement_type="ADJUSTMENT", quantity_change=-1))
    assert_rejected(r.session, StockMovement(store_id=r.store_b.id, product_id=r.product_b.id, batch_id=r.batch.id, movement_type="ADJUSTMENT", quantity_change=-1))


@pytest.mark.integration
def test_movement_creator_must_belong_to_store(schema_rows):
    r = schema_rows
    assert_rejected(r.session, StockMovement(store_id=r.store_b.id, product_id=r.product_b.id, movement_type="ADJUSTMENT", quantity_change=-1, created_by_user_id=r.user.id))


@pytest.mark.integration
def test_decimal_precision_and_signed_stock_changes_persist(schema_rows):
    r = schema_rows
    movement = StockMovement(store_id=r.store_a.id, product_id=r.product_a.id, batch_id=r.batch.id, movement_type="ADJUSTMENT", quantity_change=Decimal("-1.125"), created_by_user_id=r.user.id)
    r.session.add(movement)
    r.session.flush()
    stored = r.schema_connection.execute(select(StockMovement.quantity_change).where(StockMovement.id == movement.id)).scalar_one()
    assert stored == Decimal("-1.125")
    assert r.schema_connection.execute(select(Product.selling_price).where(Product.id == r.product_a.id)).scalar_one() == Decimal("15.75")
    assert r.user.created_at.tzinfo is None


@pytest.mark.integration
def test_nonnegative_prices_and_batch_balances_are_enforced(schema_rows):
    r = schema_rows
    assert_rejected(r.session, Product(store_id=r.store_a.id, category_id=r.category_a.id, sku="NEGATIVE", name="Invalid price", purchase_price=-1, selling_price=2))
    assert_rejected(r.session, InventoryBatch(store_id=r.store_a.id, product_id=r.product_a.id, received_quantity=2, remaining_quantity=3))


@pytest.mark.integration
def test_database_timestamp_defaults_are_utc_even_with_non_utc_session(schema_connection):
    original_timezone = schema_connection.execute(text("SELECT @@session.time_zone")).scalar_one()
    try:
        schema_connection.execute(text("SET SESSION time_zone = '+05:00'"))
        code = f"SCHEMA-TIME-{uuid4().hex}"
        schema_connection.execute(text("INSERT INTO stores (code, name) VALUES (:code, 'Timestamp test')"), {"code": code})
        timestamp = schema_connection.execute(text("SELECT created_at FROM stores WHERE code = :code"), {"code": code}).scalar_one()
        assert isinstance(timestamp, datetime)
        assert abs(utc_now() - timestamp) < timedelta(seconds=10)
    finally:
        schema_connection.execute(text("SET SESSION time_zone = :timezone"), {"timezone": original_timezone})
