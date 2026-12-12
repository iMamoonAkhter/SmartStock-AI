"""UUID-owned Phase 9 facts and read-only operational preservation helpers.

Ordinary cases reuse the outer-transaction/savepoint fixture. Historical seed
records are explicitly synthetic fixture facts, not production import bypasses.
The separate HTTP importer exercises the real two-stage Phase 5 workflow.
"""

import csv
import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from pos_helpers import post_sale, receive
from sqlalchemy import select

from app.core.database import Base
from app.models import DatasetImport, HistoricalSale
from app.services import inventory

PREFIX = "/api/data-quality"
OPERATIONAL_TABLES = frozenset({
    "stores", "users", "store_memberships", "categories", "suppliers",
    "products", "inventory_batches", "stock_movements", "stock_receipts",
    "stock_receipt_items", "stock_adjustments", "dataset_imports",
    "dataset_import_rows", "dataset_import_errors", "import_column_mappings",
    "historical_sales", "ml_training_runs", "ml_model_versions",
    "ml_evaluation_results", "ml_model_releases", "ml_model_activation_events",
    "ml_forecast_runs", "ml_forecast_points", "ml_reorder_assessments",
    "pos_sales", "pos_sale_items", "pos_sale_batch_allocations", "pos_returns",
    "pos_return_items", "pos_return_allocations",
})


@pytest.fixture
def quality_world(pos_world):
    """All inherited writes remain inside the auth fixture's outer rollback."""
    world = pos_world
    world.day = world.today - timedelta(days=3)
    return world


def _canonical(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(type(value).__name__)


def operational_snapshot(world):
    """Hash every Phase 1-8 column; reads and previews must preserve them all."""
    session = world.session
    store_id = world.auth.store.id
    snapshot = {}
    for name in sorted(OPERATIONAL_TABLES):
        table = Base.metadata.tables[name]
        if "store_id" in table.c:
            query = select(table).where(table.c.store_id == store_id)
        elif name == "stores":
            query = select(table).where(table.c.id == store_id)
        elif name == "users":
            membership = Base.metadata.tables["store_memberships"]
            query = select(table).where(table.c.id.in_(select(membership.c.user_id).where(membership.c.store_id == store_id)))
        else:
            raise AssertionError(f"Add an explicit ownership predicate for {name}")
        rows = [dict(row) for row in session.execute(query.order_by(*table.primary_key.columns)).mappings()]
        content = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=_canonical)
        snapshot[name] = (len(rows), hashlib.sha256(content.encode()).hexdigest())
    return snapshot


def assert_operational_unchanged(world, snapshot):
    world.session.expire_all()
    assert operational_snapshot(world) == snapshot


def imported_fact(world, *, source="LEGACY_FIXTURE", quantity="1.000", day=None,
                  price=None, product=None, invoice=None, line="1"):
    """Seed exact immutable imported facts for unit/integration contract tests."""
    product = product or world.milk
    nonce = uuid4().hex
    record = DatasetImport(
        store_id=world.auth.store.id, import_type="sales",
        original_filename=f"synthetic-phase9-{nonce}.csv",
        file_checksum=hashlib.sha256(nonce.encode()).hexdigest(),
        source_system=source, status="COMPLETED", total_rows=1, valid_rows=1,
        imported_rows=1, create_rows=1, columns=[], configuration={},
        created_by_user_id=world.auth.admin.id,
    )
    world.session.add(record)
    world.session.flush()
    fact = HistoricalSale(
        store_id=world.auth.store.id, product_id=product.id,
        dataset_import_id=record.id, source_row_number=2,
        sale_date=day or world.day, invoice_number=invoice or f"SYNTHETIC-{nonce}",
        line_number=line, quantity=Decimal(quantity),
        unit_price=Decimal(price or str(product.selling_price)),
        discount=Decimal("0.00"), promotion_active=False,
        source_system=source, source_kind="IMPORTED_HISTORY",
        value_hash=hashlib.sha256(f"fixture-{nonce}".encode()).hexdigest(),
    )
    world.session.add(fact)
    world.session.commit()
    return fact


def pos_fact(client, world, monkeypatch, *, quantity="1.000", day=None, product=None, **kwargs):
    """Use real receiving/checkout with an explicit synthetic fixture clock."""
    with monkeypatch.context() as clock:
        clock.setattr(inventory, "local_date", lambda store, now=None: day or world.day)
        receive(client, world, product, quantity="100.000")
        return post_sale(client, world, quantity=quantity, product=product, **kwargs)


def upload_history(client, world, *, source="LEGACY_HTTP", day=None,
                   invoice=None, quantity="1.000", confirm=True):
    """Real upload -> reviewed mapping -> confirm, with preserved source IDs."""
    buffer = StringIO(newline="")
    headers = ["date", "invoice_number", "line_number", "sku", "quantity", "unit_price"]
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerow([(day or world.day).isoformat(), invoice or f"SYNTHETIC-{uuid4().hex}", "1", world.milk.sku, quantity, str(world.milk.selling_price)])
    uploaded = client.post("/api/imports/upload", headers=world.admin_headers,
                           data={"import_type": "sales", "source_system": source},
                           files={"file": ("phase9-synthetic.csv", buffer.getvalue().encode(), "text/csv")})
    assert uploaded.status_code == 201, uploaded.text
    item = uploaded.json()
    mapped = client.post(f"/api/imports/{item['id']}/mapping", headers=world.admin_headers,
                         json={"columns": {name: name for name in headers}, "existing_policy": "skip",
                               "allow_partial": False, "approved_categories": [], "product_mappings": {},
                               "rejected_rows": [], "date_format": "ISO"})
    assert mapped.status_code == 200, mapped.text
    item = mapped.json()
    if confirm:
        confirmed = client.post(f"/api/imports/{item['id']}/confirm", headers=world.admin_headers,
                                json={"revision": item["revision"]})
        assert confirmed.status_code == 200, confirmed.text
        return confirmed.json()
    return item
