"""Phase 9 source/coverage contracts against isolated real-MySQL facts.

No owner store, demo import, receipt, inventory ledger or ML artifact is edited.
All ordinary test data rolls back at the outer transaction/savepoint boundary.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from data_quality_helpers import (
    PREFIX,
    assert_operational_unchanged,
    imported_fact,
    operational_snapshot,
    pos_fact,
    upload_history,
)
from pos_helpers import post_return
from sqlalchemy import func, select

from app.core.database import Base
from app.models import HistoricalSale, Product, StockMovement
from app.services import inventory

pytestmark = pytest.mark.integration


def intent(**fields):
    return {"idempotency_key": f"p9-{uuid4().hex}",
            "reason": "Explicit UUID-owned synthetic Phase 9 verification", **fields}


def request(client, world, method, path, *, expected=200, body=None, params=None, headers=None):
    response = client.request(method, PREFIX + path, headers=headers or world.admin_headers,
                              json=body, params=params)
    assert response.status_code == expected, response.text
    assert response.headers.get("cache-control") == "no-store"
    return response.json()


def day_detail(client, world, day=None):
    return request(client, world, "GET", f"/days/{day or world.day}")


def source(client, world, *, system="LIVE_SMARTSTOCK_POS", kind="POS_LIVE", **changes):
    body = intent(source_system=system, source_kind=kind,
                  label="Explicit synthetic fixture evidence; not real retail history",
                  classification="TEST", enabled=True, required_daily=True,
                  scope="all synthetic fixture registers", invoice_namespace="UNMAPPED",
                  verification_reference="fixture://explicit-synthetic-admin-attestation")
    body.update(changes)
    return request(client, world, "POST", "/sources", expected=201, body=body)


def period(world, *, day=None):
    chosen = (day or world.day).isoformat()
    return {"date_from": chosen, "date_to": chosen}


def review_payload(client, world, sources, *, day=None, **changes):
    day = day or world.day
    current = day_detail(client, world, day)
    body = intent(expected_version=current["version"], source_fingerprint=current["source_fingerprint"],
                  status="VERIFIED_COMPLETE", store_open=True,
                  all_required_sources_accounted=True,
                  scope_attestation="All UUID-owned synthetic fixture sources and tills explicitly accounted for",
                  closure_reference="fixture://synthetic-day-close", known_interruptions=False,
                  applicable_product_ids=[getattr(world, name).id for name in ("milk", "bread", "inactive") if getattr(world, name, None) is not None],
                  expected_sources=[{"source_id": item["id"], "scope": item["scope"],
                                     "covered_from": day.isoformat(), "covered_to": day.isoformat(),
                                     "verified": True, "missing": False,
                                     "close_reference": "fixture://synthetic-source-close"} for item in sources])
    body.update(changes)
    return body


def review(client, world, sources, *, day=None, expected=201, **changes):
    chosen = day or world.day
    body = review_payload(client, world, sources, day=chosen, **changes)
    return request(client, world, "POST", f"/days/{chosen}/review", expected=expected, body=body)


def preview(client, world, sources, *, expected=201, **changes):
    chosen_period = {key: changes.get(key, value) for key, value in period(world).items()}
    fingerprint = request(client, world, "GET", "/reconciliation", params=chosen_period)["source_fingerprint"]
    body = intent(**chosen_period, source_ids=[item["id"] for item in sources], source_fingerprint=fingerprint)
    body.update(changes)
    return request(client, world, "POST", "/training-preview", expected=expected, body=body)


def candidates(client, world):
    return request(client, world, "GET", "/overlaps", params=period(world))


def scan(client, world):
    reconciliation = request(client, world, "GET", "/reconciliation", params=period(world))
    return request(client, world, "POST", "/overlaps/scan", expected=201,
                   body=intent(**period(world), source_fingerprint=reconciliation["source_fingerprint"]))


def resolve(client, world, case, *, decision="DUPLICATE_EXCLUDE_IMPORTED", expected=201, **changes):
    reconciliation = request(client, world, "GET", "/reconciliation", params=period(world))
    body = intent(expected_version=case["version"], source_fingerprint=reconciliation["source_fingerprint"],
                  decision=decision, evidence_reference="fixture://explicit-line-proof")
    body.update(changes)
    return request(client, world, "POST", f"/overlaps/{case['case_id']}/resolve", expected=expected, body=body)


@pytest.mark.parametrize("path", ["/sources", "/days", "/overlaps", "/reconciliation", "/summary"])
def test_every_quality_listing_is_admin_only_and_private(auth_client, quality_world, path):
    w = quality_world
    before = operational_snapshot(w)
    denied = auth_client.get(PREFIX + path, headers=w.cashier_headers, params=period(w))
    assert denied.status_code == 403
    assert auth_client.get(PREFIX + path, params=period(w)).status_code == 401
    assert_operational_unchanged(w, before)


def test_imported_only_facts_preserve_exact_decimal_and_source_lineage(auth_client, quality_world):
    w = quality_world
    fact = imported_fact(w, quantity="0.125", invoice="000001", source="LEGACY_A")
    registered = source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")
    before = operational_snapshot(w)
    result = request(auth_client, w, "GET", "/reconciliation", params=period(w))
    assert Decimal(result["imported"]["gross_units"]) == Decimal("0.125")
    assert result["imported"]["line_count"] == 1
    assert Decimal(result["pos"]["gross_units"]) == Decimal("0.000")
    result = preview(auth_client, w, [registered])
    assert result["training_connected"] is False
    assert result["status"] != "ELIGIBLE_PREVIEW_ONLY"
    row = next(item for item in result["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "0.125"
    assert any(item["kind"] == "IMPORT" and item["id"] == fact.id and item["invoice_number"] == "000001" for item in row["source_lineage"])
    assert "LEGACY_A" in str(row["source_lineage"])
    assert_operational_unchanged(w, before)


def test_pos_only_facts_come_from_original_sale_items_not_duplicate_fact_table(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch, quantity="0.125")
    registered = source(auth_client, w)
    before = operational_snapshot(w)
    result = request(auth_client, w, "GET", "/reconciliation", params=period(w))
    assert result["pos"]["line_count"] == 1 and result["imported"]["line_count"] == 0
    assert Decimal(result["pos"]["gross_units"]) == Decimal("0.125")
    snapshot = preview(auth_client, w, [registered])
    row = next(item for item in snapshot["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "0.125"
    assert any(item["kind"] == "POS" and item["id"] == sale["items"][0]["id"] for item in row["source_lineage"])
    assert_operational_unchanged(w, before)


def test_test_and_demo_imports_are_discovered_unverified_without_auto_registration(auth_client, quality_world):
    w = quality_world
    imported_fact(w, source="SMARTSTOCK_TEST_GROCERY_V2")
    before = operational_snapshot(w)
    first = request(auth_client, w, "GET", "/sources")
    second = request(auth_client, w, "GET", "/sources")
    assert first == second
    discovered = next(item for item in first["discovered"] if item["source_system"] == "SMARTSTOCK_TEST_GROCERY_V2")
    assert discovered["classification"] in {"TEST", "UNVERIFIED"}
    assert not discovered.get("registered", False)
    assert_operational_unchanged(w, before)


def test_identical_value_sales_are_possible_matches_until_admin_explicit_distinct(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch, quantity="1.000")
    imported_fact(w, source="LEGACY_A", invoice="DIFFERENT-NAMESPACE", quantity="1.000")
    source(auth_client, w)
    source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")
    before = operational_snapshot(w)
    first = candidates(auth_client, w)
    assert first["total"] == 1
    candidate = first["items"][0]
    assert candidate["category"] == "POSSIBLE_MATCH" and candidate["status"] == "OPEN"
    assert first["items"][0]["case_id"] == candidates(auth_client, w)["items"][0]["case_id"]
    assert candidate["pos"]["item_id"] == sale["items"][0]["id"]
    scan(auth_client, w)
    case = candidates(auth_client, w)["items"][0]
    resolution = resolve(auth_client, w, case, decision="DISTINCT")
    assert resolution["resolution"]["decision"] == "DISTINCT"
    after = candidates(auth_client, w)["items"][0]
    assert after["status"] == "RESOLVED"
    detail = request(auth_client, w, "GET", f"/overlaps/{case['case_id']}")
    assert detail["events"][0]["reason"] and detail["events"][0]["evidence"]["reference"]
    assert_operational_unchanged(w, before)


def test_explicit_receipt_namespace_only_strengthens_candidate_and_never_auto_deduplicates(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, invoice=sale["receipt_number"], line="1", source="MAPPED_EXTERNAL")
    source(auth_client, w)
    source(auth_client, w, system="MAPPED_EXTERNAL", kind="IMPORTED_HISTORY", invoice_namespace="SMARTSTOCK_RECEIPT")
    case = candidates(auth_client, w)["items"][0]
    assert case["category"] == "EXPLICIT_RECEIPT_MAPPING" and case["status"] == "OPEN"
    assert request(auth_client, w, "GET", "/reconciliation", params=period(w))["overlaps"]["unresolved"] == 1


@pytest.mark.parametrize("decision,expected_quantity", [("DISTINCT", "2.000"), ("DUPLICATE_EXCLUDE_IMPORTED", "1.000"), ("DUPLICATE_EXCLUDE_POS", "1.000"), ("EXCLUDE_BOTH", None)])
def test_overlap_policy_never_silently_adds_ambiguous_streams(auth_client, quality_world, monkeypatch, decision, expected_quantity):
    w = quality_world
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, source="LEGACY_A")
    sources = [source(auth_client, w), source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")]
    blocked = preview(auth_client, w, sources)
    assert blocked["status"] in {"INELIGIBLE", "REQUIRES_REVIEW"}
    assert "overlap" in str(blocked["blockers"]).lower()
    scan(auth_client, w)
    resolve(auth_client, w, candidates(auth_client, w)["items"][0], decision=decision)
    review(auth_client, w, sources)
    snapshot = preview(auth_client, w, sources)
    row = next(item for item in snapshot["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == expected_quantity
    if decision == "EXCLUDE_BOTH":
        assert row["observed_kind"] == "UNKNOWN"
    assert snapshot["training_connected"] is False


def test_two_import_namespaces_same_pos_item_require_all_decisions_before_one_inclusion(auth_client, quality_world, monkeypatch):
    w = quality_world
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, source="EXPORT_A", invoice="SAME-INVOICE")
    imported_fact(w, source="EXPORT_B", invoice="SAME-INVOICE")
    sources = [source(auth_client, w), source(auth_client, w, system="EXPORT_A", kind="IMPORTED_HISTORY"), source(auth_client, w, system="EXPORT_B", kind="IMPORTED_HISTORY")]
    assert candidates(auth_client, w)["total"] == 2
    scan(auth_client, w)
    for _ in range(2):
        opened = next(item for item in candidates(auth_client, w)["items"] if item["status"] == "OPEN")
        resolve(auth_client, w, opened)
    result = preview(auth_client, w, sources)
    row = next(item for item in result["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "1.000"
    assert len(row["exclusions"]) == 2


def test_contradictory_duplicate_graph_is_blocked_instead_of_counting_two_import_copies(auth_client, quality_world, monkeypatch):
    w = quality_world
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, source="EXPORT_A")
    imported_fact(w, source="EXPORT_B")
    sources = [source(auth_client, w), source(auth_client, w, system="EXPORT_A", kind="IMPORTED_HISTORY"), source(auth_client, w, system="EXPORT_B", kind="IMPORTED_HISTORY")]
    scan(auth_client, w)
    for _ in range(2):
        opened = next(item for item in candidates(auth_client, w)["items"] if item["status"] == "OPEN")
        resolve(auth_client, w, opened, decision="DUPLICATE_EXCLUDE_POS")
    result = preview(auth_client, w, sources)
    assert result["status"] in {"INELIGIBLE", "REQUIRES_REVIEW"}
    assert "CONTRADICTORY_OVERLAP_DECISIONS" in result["blockers"]


def test_partial_returns_are_event_dated_and_never_subtracted_from_original_observed_gross(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch, quantity="2.000")
    returned_day = w.day + timedelta(days=1)
    with monkeypatch.context() as clock:
        clock.setattr(inventory, "local_date", lambda store, now=None: returned_day)
        post_return(auth_client, w, sale, quantity="0.125", restock=False)
    registered = source(auth_client, w)
    before = operational_snapshot(w)
    sale_date = request(auth_client, w, "GET", "/reconciliation", params=period(w))
    assert sale_date["pos"]["gross_units"] == "2.000" and sale_date["pos"]["return_units"] == "0.000"
    return_date = request(auth_client, w, "GET", "/reconciliation", params=period(w, day=returned_day))
    assert return_date["pos"]["gross_units"] == "0.000" and return_date["pos"]["return_units"] == "0.125"
    snapshot = preview(auth_client, w, [registered])
    row = next(item for item in snapshot["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "2.000"
    assert_operational_unchanged(w, before)


def test_damaged_nonrestock_returns_never_create_positive_stock_or_training_demand(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch, quantity="2.000")
    with monkeypatch.context() as clock:
        clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
        post_return(auth_client, w, sale, quantity="0.125", restock=False, condition="DAMAGED")
    movements = list(w.session.scalars(select(StockMovement).where(StockMovement.store_id == w.auth.store.id)))
    assert not any(item.movement_type == "RETURN" for item in movements)
    registered = source(auth_client, w)
    before = operational_snapshot(w)
    snapshot = preview(auth_client, w, [registered])
    row = next(item for item in snapshot["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "2.000"
    assert row["pos_return_quantity"] == "0.125"
    assert_operational_unchanged(w, before)


def test_verified_open_true_zero_requires_explicit_complete_evidence_and_preserves_events(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    before = operational_snapshot(w)
    reviewed = review(auth_client, w, [registered])
    assert reviewed["version"] == 1 and reviewed["status"] == "VERIFIED_COMPLETE"
    result = preview(auth_client, w, [registered])
    assert result["training_connected"] is False
    rows = [row for row in result["rows"] if row["product_id"] == w.milk.id]
    assert len(rows) == 1 and rows[0]["observed_kind"] == "VERIFIED_ZERO" and rows[0]["quantity"] == "0.000"
    detail = day_detail(auth_client, w)
    assert len(detail["events"]) == 1 and detail["events"][0]["reason"]
    assert_operational_unchanged(w, before)


@pytest.mark.parametrize("state", ["UNKNOWN", "INCOMPLETE"])
def test_unknown_or_partial_days_keep_null_missing_observations(auth_client, quality_world, state):
    w = quality_world
    registered = source(auth_client, w)
    if state == "INCOMPLETE":
        review(auth_client, w, [registered], status=state, all_required_sources_accounted=False)
    result = preview(auth_client, w, [registered])
    assert all(row["quantity"] is None and row["observed_kind"] == "UNKNOWN" for row in result["rows"])
    assert result["status"] in {"INELIGIBLE", "REQUIRES_REVIEW"}


def test_closed_day_is_not_zero_demand_open_day(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    review(auth_client, w, [registered], store_open=False)
    result = preview(auth_client, w, [registered])
    assert all(row["quantity"] is None and row["observed_kind"] == "CLOSED" for row in result["rows"])


@pytest.mark.parametrize("missing", ["source_close", "day_close", "expected_source", "not_verified", "partial_range", "unaccounted"])
def test_missing_register_or_export_evidence_blocks_verified_complete(auth_client, quality_world, missing):
    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered])
    if missing == "source_close":
        body["expected_sources"][0]["close_reference"] = ""
    elif missing == "day_close":
        body["store_open"] = False
        body["closure_reference"] = ""
    elif missing == "expected_source":
        body["expected_sources"] = []
    elif missing == "not_verified":
        body["expected_sources"][0]["verified"] = False
    elif missing == "partial_range":
        body["expected_sources"][0]["covered_from"] = (w.day + timedelta(days=1)).isoformat()
    else:
        body["all_required_sources_accounted"] = False
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=422, body=body)
    assert day_detail(auth_client, w)["version"] == 0


@pytest.mark.parametrize("offset", [0, 1, 20])
def test_current_and_future_business_days_cannot_be_attested_complete(auth_client, quality_world, offset):
    w = quality_world
    registered = source(auth_client, w)
    chosen = w.today + timedelta(days=offset)
    body = review_payload(auth_client, w, [registered], day=chosen)
    request(auth_client, w, "POST", f"/days/{chosen}/review", expected=409, body=body)


@pytest.mark.parametrize("utc_hour,utc_minute,expected", [(18, 59, 409), (19, 1, 201)])
def test_complete_day_boundary_uses_store_timezone_not_utc_calendar(auth_client, quality_world, monkeypatch, utc_hour, utc_minute, expected):
    w = quality_world
    chosen = w.day
    registered = source(auth_client, w)
    monkeypatch.setattr(inventory, "utc_now", lambda: datetime(chosen.year, chosen.month, chosen.day, utc_hour, utc_minute, tzinfo=UTC))
    body = review_payload(auth_client, w, [registered])
    request(auth_client, w, "POST", f"/days/{chosen}/review", expected=expected, body=body)


@pytest.mark.parametrize("late_kind", ["POS", "IMPORT", "RETURN"])
def test_late_source_writes_make_prior_review_stale_without_overwriting_evidence(auth_client, quality_world, monkeypatch, late_kind):
    w = quality_world
    sources = [source(auth_client, w), source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")]
    sale = pos_fact(auth_client, w, monkeypatch) if late_kind == "RETURN" else None
    original = review(auth_client, w, sources)
    if late_kind == "POS":
        pos_fact(auth_client, w, monkeypatch)
    elif late_kind == "IMPORT":
        upload_history(auth_client, w, source="LEGACY_A")
    else:
        with monkeypatch.context() as clock:
            clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
            post_return(auth_client, w, sale, quantity="0.125", restock=False)
    detail = day_detail(auth_client, w)
    assert detail["effective_status"] in {"STALE", "REOPENED"}
    assert detail["version"] == original["version"] and detail["events"][0] == original["events"][0]
    assert detail["source_fingerprint"] != original["source_fingerprint"]


def test_reopen_is_append_only_and_old_intent_replay_does_not_reapply_verified_state(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    payload = review_payload(auth_client, w, [registered])
    original = request(auth_client, w, "POST", f"/days/{w.day}/review", expected=201, body=payload)
    current = day_detail(auth_client, w)
    reopened = request(auth_client, w, "POST", f"/days/{w.day}/reopen", expected=201,
                       body=intent(expected_version=current["version"], source_fingerprint=current["source_fingerprint"]))
    assert reopened["version"] == 2 and reopened["status"] == "REOPENED"
    replay = request(auth_client, w, "POST", f"/days/{w.day}/review", body=payload)
    assert replay == original
    detail = day_detail(auth_client, w)
    assert detail["version"] == 2
    assert next(event for event in detail["events"] if event["version"] == 1) == original["events"][0]
    assert len(detail["events"]) == 2


def test_inactive_and_renamed_product_does_not_erase_original_source_identity(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, source="LEGACY_A", quantity="0.125")
    w.milk.name = "Renamed current catalog identity"
    w.milk.sku = "RENAMED-P9"
    w.milk.is_active = False
    w.session.commit()
    sources = [source(auth_client, w), source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")]
    result = preview(auth_client, w, sources)
    row = next(item for item in result["rows"] if item["product_id"] == w.milk.id)
    assert row["product_active"] is False
    assert sale["items"][0]["sku"] in str(row["source_lineage"])
    assert "LEGACY_A" in str(row["source_lineage"])


def test_no_ledger_prehistory_means_unknown_stock_context_not_verified_in_stock(auth_client, quality_world):
    w = quality_world
    imported_fact(w, source="LEGACY_A")
    registered = source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")
    result = preview(auth_client, w, [registered])
    row = next(item for item in result["rows"] if item["product_id"] == w.milk.id)
    assert row["stock_context"]["status"] == "UNKNOWN"
    assert row["stock_context"]["warnings"] and "prehistory" in str(row["stock_context"]["warnings"]).lower()


def test_source_policy_update_stales_snapshot_and_old_source_write_replay_cannot_revert(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    old = preview(auth_client, w, [registered])
    fields = {name: registered[name] for name in ("label", "classification", "enabled", "required_daily", "scope", "invoice_namespace", "verification_reference")}
    changed = request(auth_client, w, "PATCH", f"/sources/{registered['id']}",
                      body=intent(**(fields | {"expected_version": registered["version"], "label": "Revised explicitly synthetic source label"})))
    assert changed["version"] == 2
    saved = request(auth_client, w, "GET", f"/training-preview/{old['id']}")
    assert saved["stale"] is True
    assert saved["source_fingerprint"] == old["source_fingerprint"]
    assert saved["policy_fingerprint"] == old["policy_fingerprint"]
    assert saved["rows"] == old["rows"]
    assert len(changed["events"]) == 2


def test_current_mysql_membership_is_revalidated_for_every_analysis(auth_client, quality_world):
    w = quality_world
    request(auth_client, w, "GET", "/summary", params=period(w))
    w.auth.admin_membership.is_active = False
    w.session.commit()
    response = auth_client.get(PREFIX + "/summary", headers=w.admin_headers, params=period(w))
    assert response.status_code == 401


def test_foreign_source_preview_and_overlap_ids_are_indistinguishable_from_missing(auth_client, quality_world, monkeypatch):
    w = quality_world
    registered = source(auth_client, w)
    result = preview(auth_client, w, [registered])
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w)
    scan(auth_client, w)
    case = candidates(auth_client, w)["items"][0]
    for path in (f"/sources/{registered['id']}", f"/training-preview/{result['id']}", f"/overlaps/{case['case_id']}"):
        if path.startswith("/sources/"):
            fields = {name: registered[name] for name in ("label", "classification", "enabled", "required_daily", "scope", "invoice_namespace", "verification_reference")}
            body = intent(**(fields | {"expected_version": 1, "label": "Forbidden foreign edit"}))
            response = auth_client.patch(PREFIX + path, headers=w.foreign_headers, json=body)
            missing = auth_client.patch(PREFIX + "/sources/2147483647", headers=w.foreign_headers, json=body)
        else:
            response = auth_client.get(PREFIX + path, headers=w.foreign_headers)
            missing_path = "/overlaps/" + "0" * 64 if path.startswith("/overlaps/") else "/training-preview/2147483647"
            missing = auth_client.get(PREFIX + missing_path, headers=w.foreign_headers)
        assert response.status_code == 404, response.text
        assert missing.status_code == 404 and missing.json() == response.json()


@pytest.mark.parametrize("extra", ["store_id", "actor_id", "created_by_user_id", "role"])
def test_clients_cannot_override_identity_or_store_in_review_bodies(auth_client, quality_world, extra):
    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered]) | {extra: "ADMIN" if extra == "role" else w.auth.other_store.id}
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=422, body=body)


def test_same_review_key_changed_body_and_outdated_version_are_conflicts(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered])
    original = request(auth_client, w, "POST", f"/days/{w.day}/review", expected=201, body=body)
    assert request(auth_client, w, "POST", f"/days/{w.day}/review", body=body) == original
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=409, body=body | {"reason": "A different audited reason"})
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=409, body=body | {"idempotency_key": f"p9-{uuid4().hex}"})
    assert day_detail(auth_client, w)["version"] == 1


@pytest.mark.parametrize("path", ["/days", "/overlaps", "/reconciliation", "/summary"])
def test_analysis_rejects_unbounded_or_reversed_ranges(auth_client, quality_world, path):
    w = quality_world
    too_long = {"date_from": (w.day - timedelta(days=31)).isoformat(), "date_to": w.day.isoformat()}
    assert auth_client.get(PREFIX + path, headers=w.admin_headers, params=too_long).status_code == 422
    reversed_range = {"date_from": w.day.isoformat(), "date_to": (w.day - timedelta(days=1)).isoformat()}
    assert auth_client.get(PREFIX + path, headers=w.admin_headers, params=reversed_range).status_code == 422


def test_every_get_and_training_preview_preserves_all_operational_tables(auth_client, quality_world, monkeypatch):
    w = quality_world
    sale = pos_fact(auth_client, w, monkeypatch)
    imported_fact(w, source="LEGACY_A")
    sources = [source(auth_client, w), source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")]
    with monkeypatch.context() as clock:
        clock.setattr(inventory, "local_date", lambda store, now=None: w.day)
        post_return(auth_client, w, sale, quantity="0.125", restock=False)
    scan(auth_client, w)
    case = candidates(auth_client, w)["items"][0]
    before = operational_snapshot(w)
    snapshot = preview(auth_client, w, sources)
    paths = ["/sources", "/days", f"/days/{w.day}", "/overlaps", f"/overlaps/{case['case_id']}",
             "/reconciliation", "/summary", f"/training-preview/{snapshot['id']}"]
    for path in paths:
        request(auth_client, w, "GET", path, params=period(w))
        assert_operational_unchanged(w, before)
    assert w.session.scalar(select(HistoricalSale.quantity).where(HistoricalSale.store_id == w.auth.store.id)) == Decimal("1.000")
    assert w.session.get(Product, w.milk.id).selling_price == Decimal("10.01")


def test_excluding_an_observed_source_cannot_invent_verified_zero(auth_client, quality_world):
    w = quality_world
    imported_fact(w, source="LEGACY_A", quantity="0.125")
    imported_source = source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY")
    live_source = source(auth_client, w)
    review(auth_client, w, [imported_source, live_source])
    result = preview(auth_client, w, [live_source])
    row = next(item for item in result["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] is None and row["observed_kind"] == "UNKNOWN"
    assert len(row["exclusions"]) == 1 and row["warnings"]


def test_day_review_and_reopen_invalidate_saved_preview_without_rewriting_it(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    old = preview(auth_client, w, [registered])
    review(auth_client, w, [registered])
    after_review = request(auth_client, w, "GET", f"/training-preview/{old['id']}")
    assert after_review["stale"] is True and after_review["rows"] == old["rows"]
    fresh = preview(auth_client, w, [registered])
    day = day_detail(auth_client, w)
    request(auth_client, w, "POST", f"/days/{w.day}/reopen", expected=201,
            body=intent(expected_version=day["version"], source_fingerprint=day["source_fingerprint"]))
    after_reopen = request(auth_client, w, "GET", f"/training-preview/{fresh['id']}")
    assert after_reopen["stale"] is True and after_reopen["rows"] == fresh["rows"]


def test_source_audit_intent_replays_original_result_after_policy_revision(auth_client, quality_world):
    w = quality_world
    create_body = intent(source_system="LEGACY_A", source_kind="IMPORTED_HISTORY", label="Explicit synthetic fixture feed",
                         classification="TEST", enabled=True, required_daily=True, scope="all synthetic fixture registers",
                         invoice_namespace="UNMAPPED", verification_reference="fixture://original-source-proof")
    original = request(auth_client, w, "POST", "/sources", expected=201, body=create_body)
    updates = {name: original[name] for name in ("label", "classification", "enabled", "required_daily", "scope", "invoice_namespace", "verification_reference")}
    patch_body = intent(**(updates | {"expected_version": 1, "label": "Changed explicit synthetic fixture feed"}))
    changed = request(auth_client, w, "PATCH", f"/sources/{original['id']}", body=patch_body)
    assert changed["version"] == 2 and len(changed["events"]) == 2
    assert request(auth_client, w, "POST", "/sources", body=create_body) == original
    current = request(auth_client, w, "GET", "/sources")["items"][0]
    assert current["version"] == 2 and current["label"] == changed["label"]
    request(auth_client, w, "POST", "/sources", expected=409, body=create_body | {"label": "Different content for same intent"})
    request(auth_client, w, "PATCH", f"/sources/{original['id']}", expected=409,
            body=patch_body | {"idempotency_key": f"p9-{uuid4().hex}"})


@pytest.mark.parametrize("field,value", [("source_system", "SMARTSTOCK_TEST_GROCERY_V2"), ("label", "Synthetic demonstration feed")])
def test_test_source_identity_or_label_cannot_be_promoted_to_genuine_training(auth_client, quality_world, field, value):
    w = quality_world
    body = intent(source_system="LEGACY_A", source_kind="IMPORTED_HISTORY", label="Reviewed legacy register feed",
                  classification="VERIFIED_REAL", enabled=True, required_daily=True, scope="register A",
                  invoice_namespace="UNMAPPED", verification_reference="fixture://explicit-test-promotion-attempt")
    body[field] = value
    request(auth_client, w, "POST", "/sources", expected=422, body=body)


def test_unregistered_or_unverified_observed_feed_blocks_complete_coverage(auth_client, quality_world):
    w = quality_world
    imported_fact(w, source="LEGACY_A")
    registered = source(auth_client, w)
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=409,
            body=review_payload(auth_client, w, [registered]))
    unverified = source(auth_client, w, system="LEGACY_A", kind="IMPORTED_HISTORY", classification="UNVERIFIED")
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=422,
            body=review_payload(auth_client, w, [registered, unverified]))


def test_gets_do_not_even_create_quality_registry_cases_or_audit_rows(auth_client, quality_world, monkeypatch):
    w = quality_world
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w)
    tables = [table for table in Base.metadata.sorted_tables if table.name.startswith("sales_")]

    def quality_counts():
        return {table.name: w.session.scalar(select(func.count()).select_from(table).where(table.c.store_id == w.auth.store.id)) for table in tables}

    before = quality_counts()
    assert before and all(value == 0 for value in before.values())
    for path in ("/sources", "/days", f"/days/{w.day}", "/overlaps", "/reconciliation", "/summary"):
        request(auth_client, w, "GET", path, params=period(w))
    assert quality_counts() == before


def test_explicit_analysis_fact_limit_refuses_instead_of_truncating_coverage(auth_client, quality_world, monkeypatch):
    from app.services import data_quality

    w = quality_world
    for _ in range(3):
        imported_fact(w)
    before = operational_snapshot(w)
    monkeypatch.setattr(data_quality, "MAX_FACTS", 2)
    response = auth_client.get(PREFIX + "/reconciliation", headers=w.admin_headers, params=period(w))
    assert response.status_code == 409 and response.json()["code"] == "ANALYSIS_LIMIT"
    assert_operational_unchanged(w, before)


def test_verified_open_day_without_historical_product_scope_cannot_invent_zero(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    review(auth_client, w, [registered], applicable_product_ids=[])
    result = preview(auth_client, w, [registered])
    assert all(item["quantity"] is None and item["observed_kind"] == "UNKNOWN" for item in result["rows"])
    assert "HISTORICAL_PRODUCT_SCOPE_UNKNOWN" in str(result["blockers"])


def test_product_scope_foreign_identity_is_hidden_and_never_attested(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered], applicable_product_ids=[w.foreign.id])
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=404, body=body)
    assert day_detail(auth_client, w)["version"] == 0


def test_duplicate_product_scope_ids_are_rejected_instead_of_ambiguous_evidence(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered], applicable_product_ids=[w.milk.id, w.milk.id])
    request(auth_client, w, "POST", f"/days/{w.day}/review", expected=422, body=body)


def test_multiple_import_namespaces_without_pos_cannot_be_blindly_added(auth_client, quality_world):
    w = quality_world
    imported_fact(w, source="EXPORT_A", quantity="0.125", invoice="SAME-NAMESPACE-INDEPENDENT-TEXT")
    imported_fact(w, source="EXPORT_B", quantity="0.125", invoice="SAME-NAMESPACE-INDEPENDENT-TEXT")
    sources = [source(auth_client, w, system=name, kind="IMPORTED_HISTORY") for name in ("EXPORT_A", "EXPORT_B")]
    before = operational_snapshot(w)
    combined = preview(auth_client, w, sources)
    row = next(item for item in combined["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] is None and row["observed_kind"] == "UNKNOWN"
    assert "MULTIPLE_IMPORTED_NAMESPACES_REQUIRES_REVIEW" in str(combined["blockers"])
    assert len(row["source_lineage"]) == 2
    selected = preview(auth_client, w, sources[:1])
    row = next(item for item in selected["rows"] if item["product_id"] == w.milk.id)
    assert row["quantity"] == "0.125" and len(row["exclusions"]) == 1
    assert_operational_unchanged(w, before)


@pytest.mark.parametrize("separation", ["product", "date"])
def test_separate_import_namespace_product_day_cells_do_not_falsely_conflict(auth_client, quality_world, separation):
    w = quality_world
    imported_fact(w, source="EXPORT_A", quantity="0.125")
    later = w.day + timedelta(days=1) if separation == "date" else w.day
    imported_fact(w, source="EXPORT_B", quantity="2.000", product=w.bread if separation == "product" else w.milk, day=later)
    sources = [source(auth_client, w, system=name, kind="IMPORTED_HISTORY") for name in ("EXPORT_A", "EXPORT_B")]
    result = preview(auth_client, w, sources, date_to=later.isoformat())
    assert "MULTIPLE_IMPORTED_NAMESPACES_REQUIRES_REVIEW" not in str(result["blockers"])
    quantities = [row["quantity"] for row in result["rows"] if row["quantity"] is not None]
    assert sorted(quantities) == ["0.125", "2.000"]


def test_interruption_after_flushed_evidence_rolls_back_completion_and_same_intent_recovers(auth_client, quality_world, monkeypatch):
    from app.models.data_quality import (
        SalesDayCoverage,
        SalesDayCoverageEvent,
        SalesQualityIntent,
    )
    from app.services import data_quality

    w = quality_world
    registered = source(auth_client, w)
    body = review_payload(auth_client, w, [registered])
    before = operational_snapshot(w)
    original = data_quality._record_event

    def interrupted(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("Explicit synthetic interruption after evidence flush")

    with monkeypatch.context() as failure:
        failure.setattr(data_quality, "_record_event", interrupted)
        failed = auth_client.post(PREFIX + f"/days/{w.day}/review", headers=w.admin_headers, json=body)
        assert failed.status_code == 500 and failed.headers.get("cache-control") == "no-store"
        assert "synthetic interruption" not in failed.text
    for model in (SalesDayCoverage, SalesDayCoverageEvent):
        assert w.session.scalar(select(func.count()).select_from(model).where(model.store_id == w.auth.store.id)) == 0
    # The only saved intent is source creation; failed day review saved none.
    assert w.session.scalar(select(func.count()).select_from(SalesQualityIntent).where(SalesQualityIntent.store_id == w.auth.store.id)) == 1
    result = request(auth_client, w, "POST", f"/days/{w.day}/review", expected=201, body=body)
    assert result["version"] == 1 and len(result["events"]) == 1
    assert request(auth_client, w, "POST", f"/days/{w.day}/review", body=body) == result
    assert_operational_unchanged(w, before)


def test_allowed_thousand_edge_duplicate_graph_uses_bounded_iterative_components():
    from app.services import data_quality

    # One imported invoice split across 1000 candidate POS lines is inside the
    # public candidate bound. Repeated unions produce a deep parent chain;
    # recursive find() can exceed Python's recursion limit at this valid size.
    cases = [{"case_id": format(index, "064x"), "imported": {"id": 1}, "pos": {"item_id": index + 1},
              "status": "RESOLVED", "resolution": {"id": index + 1, "decision": "DUPLICATE_EXCLUDE_POS",
                                                      "reason": "Explicit synthetic split-line component proof"}}
             for index in range(1000)]
    excluded, unresolved, contradictory, reasons = data_quality._exclusions(cases)
    assert len(excluded) == 1000 and all(identity[0] == "POS" for identity in excluded)
    assert not unresolved and not contradictory and len(reasons) == 1000


@pytest.mark.parametrize("audit_kind", ["source", "day", "overlap"])
def test_audit_pages_are_private_store_scoped_and_operationally_read_only(auth_client, quality_world, monkeypatch, audit_kind):
    w = quality_world
    registered = source(auth_client, w)
    if audit_kind == "source":
        path = f"/sources/{registered['id']}/events"
    elif audit_kind == "day":
        review(auth_client, w, [registered])
        path = f"/days/{w.day}/events"
    else:
        pos_fact(auth_client, w, monkeypatch)
        imported_fact(w)
        scan(auth_client, w)
        case = candidates(auth_client, w)["items"][0]
        resolve(auth_client, w, case)
        path = f"/overlaps/{case['case_id']}/events"
    before = operational_snapshot(w)
    result = request(auth_client, w, "GET", path, params={"page": 1, "page_size": 1})
    assert result["total"] == 1 and len(result["items"]) == 1
    assert result["page"] == result["page_size"] == 1
    assert result["items"][0]["reason"] and result["items"][0]["content_hash"]
    assert request(auth_client, w, "GET", path, params={"page": 2, "page_size": 1})["items"] == []
    assert auth_client.get(PREFIX + path, headers=w.cashier_headers).status_code == 403
    assert auth_client.get(PREFIX + path, headers=w.foreign_headers).status_code == 404
    assert auth_client.get(PREFIX + path).status_code == 401
    assert auth_client.get(PREFIX + path, headers=w.admin_headers, params={"page": 0}).status_code == 422
    assert auth_client.get(PREFIX + path, headers=w.admin_headers, params={"page_size": 101}).status_code == 422
    assert_operational_unchanged(w, before)


def test_latest_twenty_embedded_events_keep_complete_paginated_immutable_source_audit(auth_client, quality_world):
    w = quality_world
    registered = source(auth_client, w)
    first_event = registered["events"][0]
    for version in range(1, 25):
        fields = {name: registered[name] for name in ("label", "classification", "enabled", "required_daily", "scope", "invoice_namespace", "verification_reference")}
        registered = request(auth_client, w, "PATCH", f"/sources/{registered['id']}",
                             body=intent(**(fields | {"expected_version": version, "label": f"Explicit synthetic source policy revision {version + 1}"})))
    assert registered["version"] == registered["events_total"] == 25
    assert len(registered["events"]) == 20
    assert [item["version"] for item in registered["events"]] == list(range(6, 26))
    assert registered["events_path"] == PREFIX + f"/sources/{registered['id']}/events"
    before = operational_snapshot(w)
    audit = request(auth_client, w, "GET", f"/sources/{registered['id']}/events", params={"page_size": 7})
    assert audit["total"] == 25 and audit["items"][0] == first_event
    all_events = []
    for page in range(1, 5):
        all_events.extend(request(auth_client, w, "GET", f"/sources/{registered['id']}/events", params={"page": page, "page_size": 7})["items"])
    assert [item["version"] for item in all_events] == list(range(1, 26))
    assert len({item["id"] for item in all_events}) == 25
    assert_operational_unchanged(w, before)


def test_day_and_overlap_event_pagination_retrieves_old_evidence_after_new_review(auth_client, quality_world, monkeypatch):
    w = quality_world
    registered = source(auth_client, w)
    first_review = review(auth_client, w, [registered])
    current = day_detail(auth_client, w)
    request(auth_client, w, "POST", f"/days/{w.day}/reopen", expected=201,
            body=intent(expected_version=current["version"], source_fingerprint=current["source_fingerprint"]))
    day_one = request(auth_client, w, "GET", f"/days/{w.day}/events", params={"page_size": 1})
    day_two = request(auth_client, w, "GET", f"/days/{w.day}/events", params={"page": 2, "page_size": 1})
    assert day_one["items"][0] == first_review["events"][0]
    assert day_one["total"] == day_two["total"] == 2 and day_two["items"][0]["version"] == 2
    pos_fact(auth_client, w, monkeypatch)
    imported_fact(w)
    scan(auth_client, w)
    case = candidates(auth_client, w)["items"][0]
    original = resolve(auth_client, w, case)
    resolve(auth_client, w, candidates(auth_client, w)["items"][0], decision="DISTINCT")
    path = f"/overlaps/{case['case_id']}/events"
    old = request(auth_client, w, "GET", path, params={"page_size": 1})
    new = request(auth_client, w, "GET", path, params={"page": 2, "page_size": 1})
    assert old["total"] == new["total"] == 2
    assert old["items"][0] == original["events"][0]
    assert old["items"][0]["version"] == 2 and new["items"][0]["version"] == 3
