"""Actual MySQL foreign-key and immutable-reference quality safety checks."""

from uuid import uuid4

import pytest
from data_quality_helpers import imported_fact, pos_fact
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, OperationalError
from test_data_quality import candidates, scan, source

from app.core.database import Base
from app.models import HistoricalSale
from app.models.data_quality import SalesOverlapCase, SalesSource, SalesSourceEvent

pytestmark = pytest.mark.integration


def rejected(session, callback):
    with pytest.raises((IntegrityError, OperationalError)) as caught, session.begin_nested():
        callback()
        session.flush()
    assert caught.value.orig.args[0] in {1062, 1451, 1452, 3819}


def test_quality_metadata_uses_restrictive_store_aware_foreign_keys():
    tables = {name: table for name, table in Base.metadata.tables.items() if name.startswith("sales_")}
    assert set(tables) == {"sales_source_registry", "sales_source_events", "sales_day_coverage", "sales_day_coverage_events", "sales_overlap_cases", "sales_overlap_resolutions", "sales_training_preview_snapshots", "sales_quality_write_intents"}
    for table in tables.values():
        assert table.foreign_key_constraints
        assert all(foreign_key.ondelete == "RESTRICT" for foreign_key in table.foreign_key_constraints)
    cases = tables["sales_overlap_cases"]
    refs = {tuple(element.target_fullname for element in key.elements) for key in cases.foreign_key_constraints}
    assert ("historical_sales.id", "historical_sales.store_id", "historical_sales.product_id") in refs
    assert ("pos_sale_items.id", "pos_sale_items.store_id", "pos_sale_items.product_id") in refs


def test_quality_audit_actor_must_belong_to_same_store(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    bad = SalesSourceEvent(store_id=w.auth.store.id, source_id=registered["id"],
                           actor_user_id=w.auth.outsider.id, version=2, action="UPDATE",
                           reason="Explicit invalid foreign-actor fixture", evidence={}, snapshot={}, content_hash="0" * 64)
    rejected(w.session, lambda: w.session.add(bad))


def test_quality_event_cannot_refer_to_foreign_store_source(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    bad = SalesSourceEvent(store_id=w.auth.other_store.id, source_id=registered["id"],
                           actor_user_id=w.auth.outsider.id, version=2, action="UPDATE",
                           reason="Explicit invalid foreign-source fixture", evidence={}, snapshot={}, content_hash="0" * 64)
    rejected(w.session, lambda: w.session.add(bad))


def test_overlap_fk_rejects_same_store_but_different_product_pair(auth_client, quality_world, monkeypatch):
    w = quality_world
    imported = imported_fact(w)
    sale = pos_fact(auth_client, w, monkeypatch, product=w.bread)
    bad = SalesOverlapCase(store_id=w.auth.store.id, case_key=uuid4().hex * 2,
                           historical_sale_id=imported.id, pos_item_id=sale["items"][0]["id"],
                           product_id=w.bread.id, local_date=w.day, actor_user_id=w.auth.admin.id,
                           category="POSSIBLE_MATCH", status="OPEN", version=1, evidence={})
    rejected(w.session, lambda: w.session.add(bad))


def test_source_and_original_facts_cannot_be_deleted_behind_retained_audit(auth_client, quality_world, monkeypatch):
    w = quality_world
    registered = source(auth_client, w)
    imported = imported_fact(w)
    pos_fact(auth_client, w, monkeypatch)
    scan(auth_client, w)
    assert candidates(auth_client, w)["total"] == 1
    rejected(w.session, lambda: w.session.execute(delete(SalesSource).where(SalesSource.id == registered["id"])))
    rejected(w.session, lambda: w.session.execute(delete(HistoricalSale).where(HistoricalSale.id == imported.id)))
    assert w.session.scalar(select(HistoricalSale.id).where(HistoricalSale.id == imported.id)) == imported.id
