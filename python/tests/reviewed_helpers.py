"""Isolated Phase 10 fixture facts and independent preservation evidence.

Native sources remain TEST. Positive audit/queue tests may replace only the
in-process read-only assembler for their exact UUID-owned store. There is no
request, environment or production bypass, and unpatched production admission
must reject the same fixture before it can train.
"""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pandas as pd
import pytest
from data_quality_helpers import OPERATIONAL_TABLES, _canonical
from sqlalchemy import select

from app.core.database import Base
from app.models import DatasetImport, DatasetImportRow, HistoricalSale

PREFIX = "/api/ml/reviewed-datasets"
PRIOR_TABLES = OPERATIONAL_TABLES | frozenset({
    "sales_source_registry", "sales_source_events", "sales_day_coverage",
    "sales_day_coverage_events", "sales_overlap_cases",
    "sales_overlap_resolutions", "sales_training_preview_snapshots",
    "sales_quality_write_intents",
})


@pytest.fixture
def reviewed_world(quality_world):
    world = quality_world
    world.reviewed_end = world.today - timedelta(days=1)
    world.reviewed_start = world.reviewed_end - timedelta(days=139)
    world.reviewed_nonce = uuid4().hex
    return world


@pytest.fixture
def reviewed_case(auth_client, reviewed_world):
    from test_data_quality import source

    world = reviewed_world
    registered = source(auth_client, world, system="PHASE10_TEST_EXPORT", kind="IMPORTED_HISTORY")
    record, facts = seed_imported_history(world, days=35, products=[world.milk])
    world.reviewed_source, world.reviewed_import, world.reviewed_facts = registered, record, facts
    world.reviewed_body = assessment_payload(world, [registered["id"]])
    return world


def prior_snapshot(world):
    """All 38 prior table columns, including Phase 9 audit/preview evidence."""
    session, store_id = world.session, world.auth.store.id
    result = {}
    for name in sorted(PRIOR_TABLES):
        table = Base.metadata.tables[name]
        if "store_id" in table.c:
            query = select(table).where(table.c.store_id == store_id)
        elif name == "stores":
            query = select(table).where(table.c.id == store_id)
        elif name == "users":
            memberships = Base.metadata.tables["store_memberships"]
            query = select(table).where(table.c.id.in_(select(memberships.c.user_id).where(memberships.c.store_id == store_id)))
        else:
            raise AssertionError(f"Add an explicit ownership predicate for {name}")
        rows = [dict(row) for row in session.execute(query.order_by(*table.primary_key.columns)).mappings()]
        encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=_canonical).encode()
        result[name] = (len(rows), hashlib.sha256(encoded).hexdigest())
    return result


def assert_prior_unchanged(world, before):
    world.session.expire_all()
    assert prior_snapshot(world) == before


def seed_imported_history(world, *, days=140, products=None, source="PHASE10_TEST_EXPORT",
                          missing_days=(), quantity_for=None):
    """Bulk seed complete original/normalized/native TEST facts, never stock.

    The live verifier separately exercises real CSV upload/mapping/confirmation.
    This helper only inserts into the auth fixture's outer rollback transaction.
    """
    products = products or [world.milk, world.bread]
    nonce = uuid4().hex
    start = world.reviewed_end - timedelta(days=days - 1)
    observations = [(offset, product) for offset in range(days) for product in products if offset not in missing_days]
    record = DatasetImport(
        store_id=world.auth.store.id, import_type="sales", source_system=source,
        original_filename=f"explicit-synthetic-phase10-{nonce}.csv",
        file_checksum=hashlib.sha256(nonce.encode()).hexdigest(), status="COMPLETED",
        total_rows=len(observations), valid_rows=len(observations), create_rows=len(observations),
        imported_rows=len(observations), columns=["date", "invoice_number", "line_number", "sku", "quantity", "unit_price"],
        configuration={"date_format": "ISO", "synthetic_fixture_only": True},
        created_by_user_id=world.auth.admin.id,
    )
    world.session.add(record)
    world.session.flush()
    facts = []
    for row_number, (offset, product) in enumerate(observations, start=2):
        day = start + timedelta(days=offset)
        quantity = Decimal(str(quantity_for(offset, product) if quantity_for else Decimal("1.125") + Decimal(offset % 14)))
        invoice = f"SYNTHETIC-{nonce[:12]}-{offset:04d}-{product.id}"
        values = {"product_id": product.id, "sale_date": day.isoformat(), "quantity": format(quantity, ".3f"),
                  "unit_price": format(product.selling_price, ".2f"), "discount": "0.00", "promotion_active": False}
        value_hash = hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        original = {"date": day.isoformat(), "invoice_number": invoice, "line_number": "1",
                    "sku": product.sku, "quantity": format(quantity, ".3f"), "unit_price": format(product.selling_price, ".2f")}
        normalized = {**values, "product_name": product.name, "sku": product.sku, "barcode": product.barcode,
                      "invoice_number": invoice, "line_number": "1", "source_system": source, "value_hash": value_hash}
        world.session.add(DatasetImportRow(store_id=world.auth.store.id, dataset_import_id=record.id,
                                          row_number=row_number, original=original, normalized=normalized,
                                          status="valid", action="create", errors=[]))
        fact = HistoricalSale(store_id=world.auth.store.id, product_id=product.id, sale_date=day,
                              invoice_number=invoice, line_number="1", quantity=quantity,
                              unit_price=product.selling_price, discount=Decimal("0.00"), promotion_active=False,
                              source_system=source, source_kind="IMPORTED_HISTORY", dataset_import_id=record.id,
                              source_row_number=row_number, value_hash=value_hash)
        world.session.add(fact)
        facts.append(fact)
    world.session.commit()
    return record, facts


def assessment_payload(world, source_ids, *, days=35, products=None, **changes):
    products = products or [world.milk]
    result = {"idempotency_key": f"p10-assess-{uuid4().hex}",
              "reason": "Explicit isolated SYNTHETIC engineering assessment",
              "date_from": (world.reviewed_end - timedelta(days=days - 1)).isoformat(),
              "date_to": world.reviewed_end.isoformat(), "source_ids": source_ids,
              "products": [{"product_id": item.id, "sku": item.sku, "unit": item.unit,
                            "identity_evidence_reference": "fixture://SYNTHETIC-historical-unit-identity-proof"} for item in products]}
    result.update(changes)
    return result


def approval_payload(dataset, **changes):
    result = {"idempotency_key": f"p10-approve-{uuid4().hex}",
              "reason": "Explicit isolated SYNTHETIC engineering approval",
              "expected_version": dataset["version"], "manifest_hash": dataset["manifest_hash"],
              "review_acknowledged": True, "unit_identity_acknowledged": True,
              "evidence_reference": "fixture://SYNTHETIC-test-only-approval"}
    result.update(changes)
    return result


def training_payload(dataset, **changes):
    result = {"dataset_type": "reviewed_sales", "reviewed_dataset_id": dataset["id"],
              "horizon": 7, "preset": "development", "request_key": f"p10-train-{uuid4().hex}",
              "data_fingerprint": dataset["manifest_hash"]}
    result.update(changes)
    return result


def call(client, world, method, path, *, expected=200, body=None, params=None, headers=None):
    response = client.request(method, PREFIX + path, headers=headers or world.admin_headers,
                              json=body, params=params)
    assert response.status_code == expected, response.text
    assert response.headers.get("cache-control") == "no-store"
    return response.json()


def install_simulated_eligibility(world, monkeypatch):
    """Only pure assessment is simulated; every SQL source remains TEST.

    Positive transaction/race tests need a qualifying reader without falsely
    registering synthetic sources as retail history. Native facts, identities,
    fingerprints, MySQL locks, approvals and intents remain real. Restoring the
    real assembler MUST make this same fixture fail production training.
    """
    from app.ml import reviewed_data
    from app.ml.data import _dates, assess_eligibility, audit_observations

    real = reviewed_data.assemble_reviewed

    def simulated(session, store, selected, settings=None):
        actual = real(session, store, selected, settings)
        if store.id != world.auth.store.id:
            return actual
        result = deepcopy(actual)
        allowed = {"SOURCE_NOT_GENUINE", "COVERAGE_UNKNOWN"}
        unexpected = {problem["code"] for problem in result["blockers"]} - allowed
        if unexpected:
            raise RuntimeError("Synthetic assessor cannot hide non-fixture identity, overlap or calendar blockers.")
        records = []
        for block in result["blocks"]:
            for cell in block["rows"]:
                if cell["quantity"] is None:
                    raise RuntimeError("Synthetic positive assessor never imputes a missing quantity.")
                cell["blockers"] = []
                records.append({"series_id": f"product:{cell['product_id']}", "entity": str(cell["product_id"]),
                                "group": "category-not-used-without-asof-history", "date": cell["local_date"],
                                "target": cell["quantity"]})
            block["block_hash"] = reviewed_data.block_checksum(block)
        frame = _dates(pd.DataFrame(records))
        result["eligibility"] = assess_eligibility(frame, audit_observations(frame), settings)
        result["blockers"] = []
        result["warnings"] = result["warnings"] + ["SYNTHETIC in-process test assessor only; production TEST sources stay blocked."]
        result["block_hashes"] = [block["block_hash"] for block in result["blocks"]]
        result["manifest_hash"] = reviewed_data.digest({key: value for key, value in result.items() if key not in {"blocks", "manifest_hash"}})
        return result

    monkeypatch.setattr(reviewed_data, "assemble_reviewed", simulated)
    return real
