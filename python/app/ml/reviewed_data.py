"""Explicit multiwindow observed-sales origin; legacy history is untouched.

No permission override, synthetic switch, training, file publication or SQL
writes exist here. Engineering harnesses can consume blocked exact cells, but
the production loader requires genuine approved current provenance.
"""

import hashlib
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
from sqlalchemy import select, tuple_

from app.core.config import get_settings
from app.ml.data import (
    Dataset,
    DatasetError,
    _dates,
    assess_eligibility,
    audit_observations,
    canonical_json,
)
from app.ml.features import FEATURE_NAMES
from app.models import DatasetImportRow, Product, Store
from app.models.data_quality import SalesDayCoverage
from app.models.reviewed_datasets import (
    ReviewedDataset,
    ReviewedDatasetBlock,
    ReviewedDatasetEvent,
    ReviewedDatasetProduct,
    ReviewedDatasetSource,
)
from app.services import data_quality as quality
from app.services import inventory

ORIGIN = "reviewed_sales"
CONTRACT = "smartstock.reviewed-observed-sales.v1"
LABEL = "QUALITY-REVIEWED OBSERVED SALES"
MAX_DAYS, MAX_PRODUCTS, MAX_FACTS = 366, 20, 50_000
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
RELEASE_SUPPORT = {"supported": False, "code": "REVIEWED_RELEASE_UNSUPPORTED",
                   "reason": "This explicitly reviewed origin supports historical evaluation only. Phase 7 source/refit/inference provenance has not been extended; no release or activation is permitted."}
WARNINGS = [
    "Targets are observed gross sales, not latent customer demand; stockout context remains UNKNOWN/PARTIAL.",
    "Return quantities remain separate on return event dates and never silently reduce training targets.",
    "Historical imported units are not native snapshots; explicit product identity/unit evidence and approval acknowledgement are required.",
    "A reviewed dataset and an evaluated model never activate a release automatically.",
]


class ReviewedDatasetError(DatasetError):
    def __init__(self, message, *, code="REVIEWED_DATASET_INVALID", status_code=422):
        super().__init__(message)
        self.code, self.status_code = code, status_code


def fail(message, code="REVIEWED_DATASET_INVALID", status=422):
    raise ReviewedDatasetError(message, code=code, status_code=status)


def digest(value):
    return hashlib.sha256(canonical_json(value)).hexdigest()


def blocker(code, message, local_date=None, product_id=None):
    return {"code": code, "message": message, "local_date": local_date, "product_id": product_id}


def lock_catalog(session, store_id):
    """Store must already be locked; freeze current identities before RR reads.

    Legacy catalog updates lock products directly rather than acquiring Store.
    Current reads of all bounded products prevent SKU/unit/name edits from
    slipping between validation and immutable publication.
    """
    rows = list(session.scalars(select(Product).where(Product.store_id == store_id)
        .order_by(Product.id).limit(101).with_for_update().execution_options(populate_existing=True)))
    if len(rows) > 100:
        fail("Current-store catalog exceeds the inherited 100-product review scope.", "ANALYSIS_LIMIT", 409)
    return rows


def _scope(selection):
    try:
        start, end = date.fromisoformat(selection["date_from"]), date.fromisoformat(selection["date_to"])
        products = selection["products"]
        ids = [item["product_id"] for item in products]
    except (KeyError, TypeError, ValueError):
        fail("The immutable dataset scope is malformed.", "MANIFEST_INVALID")
    if not 0 <= (end - start).days < MAX_DAYS or end == date.max or start.year < 1000:
        fail("Choose an ordered local range of at most 366 days.", "RANGE_INVALID")
    if not 1 <= len(products) <= MAX_PRODUCTS or len(set(ids)) != len(ids):
        fail("Choose one to twenty distinct current-store products.", "SCOPE_INVALID")
    if not 1 <= len(selection.get("source_ids", [])) <= 20 or len(set(selection["source_ids"])) != len(selection["source_ids"]):
        fail("Choose one to twenty distinct registered sources.", "SCOPE_INVALID")
    return start, end, products


def block_checksum(block):
    return digest({key: value for key, value in block.items() if key != "block_hash"})


def stitch_blocks(blocks, selection):
    """Pure exact tiling and cell/lineage integrity, with no silent truncation."""
    start, end, products = _scope(selection)
    cursor, rows, facts, seen_facts = start, [], 0, set()
    product_ids = sorted(item["product_id"] for item in products)
    scopes = {item["product_id"]: item for item in products}
    expected_blocks = ((end - start).days // 31) + 1
    if len(blocks) != expected_blocks:
        fail("The declared dataset has missing or extra review windows.", "WINDOW_SEAM_INVALID")
    for position, block in enumerate(blocks, 1):
        last = cursor + timedelta(days=min(30, (end - cursor).days))
        if block.get("position") != position or block.get("date_from") != cursor.isoformat() or block.get("date_to") != last.isoformat():
            fail("Review windows overlap, are out of order, or leave a calendar seam.", "WINDOW_SEAM_INVALID")
        if block.get("block_hash") != block_checksum(block):
            fail("A stored lineage block checksum does not match its exact content.", "MANIFEST_CORRUPT", 409)
        count = block.get("raw_fact_count")
        if type(count) is not int or not 0 <= count <= 5000:
            fail("A review window exceeds the 5000-source-fact bound.", "ANALYSIS_LIMIT", 409)
        facts += count
        if facts > MAX_FACTS:
            fail("The complete dataset exceeds 50000 source facts. Nothing was truncated.", "ANALYSIS_LIMIT", 409)
        expected = [(day.isoformat(), product_id) for day in quality._range(cursor, last) for product_id in product_ids]
        actual = [(row.get("local_date"), row.get("product_id")) for row in block.get("rows", [])]
        if actual != expected or len(actual) > 1000:
            fail("Every selected product/date needs exactly one ordered cell in every block.", "CELL_SEAM_INVALID")
        for row in block["rows"]:
            declared = scopes[row["product_id"]]
            if row.get("sku") != declared["sku"] or row.get("unit") != declared["unit"]:
                fail("A cell's SKU or unit differs from its explicitly declared product identity.", "HISTORICAL_IDENTITY_MISMATCH", 409)
            quantity = row.get("quantity")
            if quantity is not None:
                if not isinstance(quantity, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,3})?", quantity):
                    fail("Immutable targets must remain exact nonnegative Decimal strings.", "MANIFEST_CORRUPT", 409)
                try:
                    value = Decimal(quantity)
                except (ValueError, TypeError, ArithmeticError):
                    fail("An observed cell has an invalid Decimal target.", "MANIFEST_CORRUPT", 409)
                if not value.is_finite() or value < 0 or value > Decimal("99999999999.999") or value.as_tuple().exponent < -3:
                    fail("Observed targets must be finite nonnegative three-decimal quantities.", "MANIFEST_CORRUPT", 409)
            for fact in row.get("source_lineage", []):
                identity = fact.get("kind"), fact.get("id")
                if identity in seen_facts:
                    fail("One native source fact appears in more than one dataset cell.", "DUPLICATE_FACT", 409)
                seen_facts.add(identity)
        rows.extend(block["rows"])
        cursor = last + timedelta(days=1)
    if cursor != end + timedelta(days=1):
        fail("The assembled horizon differs from the declared horizon.", "WINDOW_SEAM_INVALID")
    return rows


def _day_snapshot(block, day):
    """Project a bounded native block to the exact Phase 9 single-day shape.

    Source rows retain primary-key order. Registry, catalog and first recorded
    movements remain store-wide, exactly as in ``quality._collect(day, day)``.
    This keeps existing daily fingerprints while avoiding repeated SQL reads
    under admission's Store/catalog locks. Never substitute a block fingerprint
    for the fingerprint attested by an individual coverage review.
    """
    cases = [row for row in block["cases"] if row.local_date == day]
    case_ids = {row.id for row in cases}
    resolutions = [row for row in block["resolutions"] if row.case_id in case_ids]
    store = SimpleNamespace(timezone=block["timezone"])
    data = {**block, "start": day, "end": day,
        "imports": [row for row in block["imports"] if row.sale_date == day],
        "pos": [(row, sale) for row, sale in block["pos"] if sale.business_date == day],
        "returns": [(row, returned) for row, returned in block["returns"] if returned.business_date == day],
        "movements": [row for row in block["movements"] if inventory.local_date(store, row.created_at) == day],
        "cases": cases, "resolutions": resolutions,
        "latest": {row.case_id: row for row in resolutions}}
    data["candidates"] = quality._candidates(data)
    policy = {"sources": [quality._source_value(row) for row in data["sources"]],
        "resolutions": [{"case_id": row.case_id, "version": row.version, "decision": row.decision,
            "hash": row.content_hash} for row in resolutions]}
    data["policy_fingerprint"] = quality._hash(policy)
    data["source_fingerprint"] = quality._hash({
        "store_id": data["store_id"], "timezone": data["timezone"],
        "date_from": day.isoformat(), "date_to": day.isoformat(),
        "imports": [{"id": row.id, "product_id": row.product_id, "date": row.sale_date.isoformat(),
            "source": row.source_system, "source_kind": row.source_kind, "invoice": row.invoice_number,
            "line": row.line_number, "quantity": quality._qty(row.quantity), "unit_price": quality._money(row.unit_price),
            "discount": quality._money(row.discount), "value_hash": row.value_hash,
            "import_id": row.dataset_import_id} for row in data["imports"]],
        "pos": [{"id": row.id, "sale_id": sale.id, "date": sale.business_date.isoformat(),
            "receipt": sale.receipt_number, "product_id": row.product_id, "sku": row.sku,
            "quantity": quality._qty(row.quantity), "price": quality._money(row.unit_price),
            "total": quality._money(row.line_total)} for row, sale in data["pos"]],
        "returns": [{"id": row.id, "return_id": returned.id, "date": returned.business_date.isoformat(),
            "sale_item_id": row.sale_item_id, "quantity": quality._qty(row.quantity),
            "refund": quality._money(row.refund_amount), "restock": row.restock,
            "condition": row.item_condition} for row, returned in data["returns"]],
        "products": [{"id": row.id, "sku": row.sku, "barcode": row.barcode,
            "active": row.is_active, "unit": row.unit} for row in data["products"]],
        "movements": [{"id": row.id, "product_id": row.product_id, "kind": row.movement_type,
            "quantity": quality._qty(row.quantity_change), "at": quality._stamp(row.created_at),
            "batch_id": row.batch_id} for row in data["movements"]],
        "tracking_start": {str(key): quality._stamp(value) for key, value in data["first"].items()},
        "policy": policy, "candidate_keys": [row["case_id"] for row in data["candidates"]]})
    return data


def _day_review(data, row):
    """Phase 9's events-free day response from a batched coverage row, no SQL.

    Native-equivalence regressions pin the full response and canonical hashes
    to the untouched Phase 9 reader, including stale/closed/missing evidence.
    """
    local_date = data["start"]
    unresolved = sum(item["status"] != "RESOLVED" for item in data["candidates"])
    status = row.status if row else "UNKNOWN"
    stale = bool(row and row.source_fingerprint != data["source_fingerprint"])
    effective = "STALE" if stale else "CONFLICT" if unresolved else status
    warnings = []
    if stale:
        warnings.append("Prior evidence is stale: source facts, product identity, stock context or source policy changed. Re-review is required.")
    if effective != "VERIFIED_COMPLETE":
        warnings.append("Missing or incomplete coverage is not zero-sales evidence.")
    if row and row.evidence.get("store_open") is False:
        warnings.append("Closed store day is not an open zero-demand observation.")
    result = {"local_date": local_date.isoformat(), "status": status, "effective_status": effective,
        "version": row.version if row else 0, "source_fingerprint": data["source_fingerprint"],
        "reviewed_fingerprint": row.source_fingerprint if row else None,
        "policy_fingerprint": data["policy_fingerprint"], "evidence": row.evidence if row else None, "events": [],
        "products": [{"id": item.id, "sku": item.sku, "name": item.name,
            "is_active": item.is_active} for item in data["products"]],
        "observed": {"imported_units": quality._qty(sum((item.quantity for item in data["imports"]), Decimal(0))),
            "pos_units": quality._qty(sum((item.quantity for item, _ in data["pos"]), Decimal(0))),
            "return_units": quality._qty(sum((item.quantity for item, _ in data["returns"]), Decimal(0)))},
        "unresolved_overlaps": unresolved, "warnings": warnings}
    if not row:
        result.update(events_total=0, events_path=f"/api/data-quality/days/{local_date}/events")
    return result


def _assemble_block(session, store, selection, start, end, position):
    reader = SimpleNamespace(store=store)
    try:
        data = quality._collect(session, reader, start, end)
    except quality.DataQualityError as error:
        fail(str(error), error.code, error.status_code)
    sources = {row.id: row for row in data["sources"]}
    if any(key not in sources for key in selection["source_ids"]):
        fail("Source not found.", "NOT_FOUND", 404)
    selected = {sources[key].source_system for key in selection["source_ids"]}
    product_scopes = {item["product_id"]: item for item in selection["products"]}
    excluded, unresolved, contradictory, reasons = quality._exclusions(data["candidates"])
    facts = defaultdict(list)
    import_pairs = [(row.dataset_import_id, row.source_row_number) for row in data["imports"] if row.product_id in product_scopes]
    normalized = {}
    if import_pairs:
        normalized = {(row.dataset_import_id, row.row_number): row.normalized for row in session.scalars(
            select(DatasetImportRow).where(DatasetImportRow.store_id == store.id,
                tuple_(DatasetImportRow.dataset_import_id, DatasetImportRow.row_number).in_(import_pairs)))}
    for row in data["imports"]:
        if row.product_id not in product_scopes:
            continue
        native = normalized.get((row.dataset_import_id, row.source_row_number))
        facts[(row.sale_date, row.product_id)].append({"kind": "IMPORT", "id": row.id, "source_system": row.source_system,
            "quantity": quality._qty(row.quantity), "unit_price": quality._money(row.unit_price),
            "dataset_import_id": row.dataset_import_id, "source_row_number": row.source_row_number,
            "invoice_number": row.invoice_number, "line_number": row.line_number,
            "source_kind": row.source_kind, "sku_snapshot": native.get("sku") if isinstance(native, dict) else None,
            "product_identity_snapshot": native.get("product_id") if isinstance(native, dict) else None,
            "unit_snapshot": None, "unit_evidence_policy": "EXPLICIT_EXTERNAL_IDENTITY_UNIT_ACKNOWLEDGEMENT"})
    for row, sale in data["pos"]:
        if row.product_id in product_scopes:
            facts[(sale.business_date, row.product_id)].append({"kind": "POS", "id": row.id,
                "source_system": quality.POS_SOURCE, "quantity": quality._qty(row.quantity), "unit_price": quality._money(row.unit_price),
                "sale_id": sale.id, "receipt_number": sale.receipt_number, "source_kind": "POS_LIVE",
                "sku_snapshot": row.sku, "unit_snapshot": row.unit, "product_identity_snapshot": row.product_id})
    returns = defaultdict(Decimal)
    for row, returned in data["returns"]:
        returns[(returned.business_date, row.product_id)] += row.quantity
    coverage_rows = {row.local_date: row for row in session.scalars(select(SalesDayCoverage).where(
        SalesDayCoverage.store_id == store.id, SalesDayCoverage.local_date.between(start, end)))}
    rows, day_reviews = [], []
    for day in quality._range(start, end):
        coverage = coverage_rows.get(day)
        review = _day_review(_day_snapshot(data, day), coverage)
        day_reviews.append({"local_date": day.isoformat(), "coverage_id": coverage.id if coverage else None,
            "coverage_version": review["version"], "status": review["effective_status"],
            "source_fingerprint": review["source_fingerprint"], "reviewed_fingerprint": review["reviewed_fingerprint"],
            "evidence": review["evidence"]})
        for product_id, scope in sorted(product_scopes.items()):
            problems, lineage, kept = [], [], []
            def add(code, message, target=problems, cell_day=day, cell_product=product_id):
                target.append(blocker(code, message, cell_day.isoformat(), cell_product))
            if review["effective_status"] != "VERIFIED_COMPLETE":
                add("COVERAGE_" + review["effective_status"], "A fresh verified-complete source day is required.")
            evidence = review["evidence"] or {}
            closed = evidence.get("store_open") is False
            if closed:
                add("CLOSED_DAY", "Closed days are not open zero-observed-sales labels.")
            if day >= inventory.local_date(store):
                add("CURRENT_OR_FUTURE_DAY", "Current partial or future store-local dates cannot train.")
            for fact in facts[(day, product_id)]:
                identity = fact["kind"], fact["id"]
                removed = identity in excluded or fact["source_system"] not in selected
                entry = {**fact, "included": not removed, "exclusion_reasons": reasons.get(identity, []) + ([] if fact["source_system"] in selected else [{"reason": "Source not selected by explicit policy."}])}
                lineage.append(entry)
                if removed:
                    continue
                kept.append(fact)
                if identity in unresolved:
                    add("UNRESOLVED_OVERLAP", "A retained fact has unresolved possible overlap.")
                if identity in contradictory:
                    add("CONTRADICTORY_OVERLAP_DECISIONS", "Duplicate decisions retain conflicting representations.")
                if fact["sku_snapshot"] != scope["sku"] or fact["product_identity_snapshot"] != product_id:
                    add("HISTORICAL_IDENTITY_MISMATCH", "Native source identity is absent or differs from the declared product/SKU.")
                if fact["kind"] == "POS" and fact["unit_snapshot"] != scope["unit"]:
                    add("HISTORICAL_UNIT_MISMATCH", "Native POS unit differs from the explicitly declared unit.")
            if any(item["local_date"] == day.isoformat() and item["product_id"] == product_id and item["status"] != "RESOLVED" for item in data["candidates"]):
                add("UNRESOLVED_OVERLAP", "All possible same-product/day overlaps require explicit review.")
            if len({fact["source_system"] for fact in kept if fact["kind"] == "IMPORT"}) > 1:
                add("MULTIPLE_IMPORTED_NAMESPACES_REQUIRES_REVIEW", "Retained imported namespaces cannot be assumed additive.")
            if contradictory and any((fact["kind"], fact["id"]) in contradictory for fact in facts[(day, product_id)]):
                add("CONTRADICTORY_OVERLAP_DECISIONS", "A duplicate-connected component retains more than one representation.")
            if kept:
                quantity, observed = quality._qty(sum((Decimal(fact["quantity"]) for fact in kept), Decimal(0))), "OBSERVED_SALES"
                if any(item["code"] in {"UNRESOLVED_OVERLAP", "CONTRADICTORY_OVERLAP_DECISIONS", "MULTIPLE_IMPORTED_NAMESPACES_REQUIRES_REVIEW"} for item in problems):
                    quantity, observed = None, "UNKNOWN"
            elif facts[(day, product_id)]:
                quantity, observed = None, "UNKNOWN"
                add("EXCLUDED_OBSERVATIONS_NOT_ZERO", "Excluding positive source facts does not establish a true zero.")
            elif review["effective_status"] == "VERIFIED_COMPLETE" and not closed and product_id in evidence.get("applicable_product_ids", []):
                quantity, observed = "0.000", "VERIFIED_ZERO"
            else:
                quantity, observed = None, "CLOSED" if closed else "UNKNOWN"
                add("HISTORICAL_PRODUCT_SCOPE_UNKNOWN", "Missing history or historical applicability cannot be zero-filled.")
            if quantity is not None and Decimal(quantity) > Decimal("99999999999.999"):
                add("QUANTITY_OVERFLOW", "The derived daily quantity exceeds the bounded Decimal contract.")
            rows.append({"local_date": day.isoformat(), "product_id": product_id, "sku": scope["sku"], "unit": scope["unit"],
                "quantity": quantity, "observed_kind": observed, "coverage_status": review["effective_status"],
                "coverage_id": coverage.id if coverage else None, "coverage_version": review["version"],
                "source_fingerprint": review["source_fingerprint"], "source_lineage": lineage,
                "pos_return_quantity": quality._qty(returns[(day, product_id)]), "blockers": problems,
                "warnings": list(WARNINGS), "stock_context": quality._stock_context(data, product_id, day)})
    block = {"position": position, "date_from": start.isoformat(), "date_to": end.isoformat(),
        "source_fingerprint": data["source_fingerprint"], "policy_fingerprint": data["policy_fingerprint"],
        "coverage_fingerprint": digest(day_reviews), "day_reviews": day_reviews,
        "raw_fact_count": len(data["imports"]) + len(data["pos"]) + len(data["returns"]), "rows": rows}
    return block | {"block_hash": block_checksum(block)}


def assemble_reviewed(session, store, selection, settings=None):
    start, end, scopes = _scope(selection)
    settings = settings or get_settings()
    native = {row.id: row for row in session.scalars(select(Product).where(Product.store_id == store.id, Product.id.in_([item["product_id"] for item in scopes])))}
    if len(native) != len(scopes):
        fail("Product not found.", "NOT_FOUND", 404)
    products = []
    for scope in scopes:
        product = native[scope["product_id"]]
        products.append({**scope, "name": product.name, "barcode": product.barcode, "is_active": product.is_active})
        if product.sku != scope["sku"] or product.unit != scope["unit"]:
            fail("The selected product SKU or unit changed. Review a fresh declared scope.", "PRODUCT_IDENTITY_CHANGED", 409)
    registry = {row.id: row for row in quality._sources(session, store.id)}
    if any(key not in registry for key in selection["source_ids"]):
        fail("Source not found.", "NOT_FOUND", 404)
    sources = [quality._source_value(registry[key]) for key in selection["source_ids"]]
    blockers = [blocker("SOURCE_NOT_GENUINE", "Selected sources must be enabled VERIFIED_REAL retail observations; TEST/UNVERIFIED cannot train.")
        for item in sources if not item["enabled"] or item["classification"] != "VERIFIED_REAL"
        or quality._test_name(item["source_system"] + " " + item["label"])]
    blocks, cursor = [], start
    while cursor <= end:
        last = cursor + timedelta(days=min(30, (end - cursor).days))
        blocks.append(_assemble_block(session, store, selection, cursor, last, len(blocks) + 1))
        cursor = last + timedelta(days=1)
    rows = stitch_blocks(blocks, selection)
    blockers.extend(problem for row in rows for problem in row["blockers"])
    records = [{"series_id": f"product:{row['product_id']}", "entity": str(row["product_id"]),
        "group": "category-not-used-without-asof-history", "date": row["local_date"], "target": row["quantity"]}
        for row in rows if row["quantity"] is not None]
    frame = _dates(pd.DataFrame(records, columns=["series_id", "date", "target", "entity", "group"]))
    audit = audit_observations(frame)
    eligibility = assess_eligibility(frame, audit, settings)
    if len(frame) != len(rows):
        blockers.append(blocker("UNKNOWN_TRAINING_CELLS", "Every requested product/calendar date needs a verified nonnegative observed label.") )
    if not eligibility["can_train"]:
        blockers.append(blocker("INSUFFICIENT_HISTORY", eligibility["reason"]))
    if blockers:
        eligibility = eligibility | {"can_train": False, "reason": "Review all source, coverage, identity, overlap and history blockers before approval."}
    days = (end - start).days + 1
    origins = [end - timedelta(days=offset) for offset in (21, 14, 7)] if days >= 28 else []
    windows = {"horizon": 7, "validation_origins": [day.isoformat() for day in origins[:2]],
        "test_origin": origins[-1].isoformat() if origins else None, "feature_names": FEATURE_NAMES,
        "preferred_history_days": 140, "origins": [{"split": "validation" if index < 2 else "test", "origin": day.isoformat(),
            "train_from": start.isoformat(), "train_through": day.isoformat(), "forecast_from": (day + timedelta(days=1)).isoformat(),
            "forecast_through": (day + timedelta(days=7)).isoformat()} for index, day in enumerate(origins)]}
    counts = {"days": days, "products": len(products), "cells": len(rows),
        "observed_cells": sum(row["observed_kind"] == "OBSERVED_SALES" for row in rows),
        "verified_zero_cells": sum(row["observed_kind"] == "VERIFIED_ZERO" for row in rows),
        "included_facts": sum(fact["included"] for row in rows for fact in row["source_lineage"]),
        "excluded_facts": sum(not fact["included"] for row in rows for fact in row["source_lineage"]),
        "raw_facts": sum(block["raw_fact_count"] for block in blocks), "blocks": len(blocks)}
    source_hash = digest([{"position": block["position"], "source": block["source_fingerprint"], "policy": block["policy_fingerprint"], "coverage": block["coverage_fingerprint"]} for block in blocks])
    core = {"contract_version": CONTRACT, "dataset_type": ORIGIN, "store_id": store.id, "timezone": store.timezone,
        "date_from": start.isoformat(), "date_to": end.isoformat(), "products": products, "sources": sources,
        "source_fingerprint": source_hash, "catalog_fingerprint": digest(products), "counts": counts,
        "eligibility": eligibility, "evaluation_windows": windows, "blockers": blockers, "warnings": WARNINGS,
        "block_hashes": [block["block_hash"] for block in blocks]}
    result = core | {"blocks": blocks, "manifest_hash": digest(core)}
    if len(canonical_json(result)) > MAX_MANIFEST_BYTES:
        fail("The complete reviewed manifest exceeds the bounded 16 MiB development limit.", "ANALYSIS_LIMIT", 409)
    return result


def _stored(session, store_id, dataset_id):
    row = session.scalar(select(ReviewedDataset).where(ReviewedDataset.id == dataset_id, ReviewedDataset.store_id == store_id))
    if row is None:
        fail("Reviewed dataset not found.", "NOT_FOUND", 404)
    blocks = list(session.scalars(select(ReviewedDatasetBlock).where(ReviewedDatasetBlock.dataset_id == row.id, ReviewedDatasetBlock.store_id == store_id).order_by(ReviewedDatasetBlock.position)))
    snapshots = [block.snapshot for block in blocks]
    try:
        stitch_blocks(snapshots, row.selection)
    except ReviewedDatasetError:
        fail("Stored dataset windows or cells failed immutable lineage verification.", "MANIFEST_CORRUPT", 409)
    core = row.snapshot
    expected_selection = {"date_from": core.get("date_from"), "date_to": core.get("date_to"),
        "source_ids": [item["id"] for item in core.get("sources", [])],
        "products": [{key: item[key] for key in ("product_id", "sku", "unit", "identity_evidence_reference")} for item in core.get("products", [])]}
    if (row.manifest_hash != digest(core) or row.selection != expected_selection
            or row.store_id != core.get("store_id") or row.timezone != core.get("timezone")
            or row.date_from.isoformat() != core.get("date_from") or row.date_to.isoformat() != core.get("date_to")
            or row.source_fingerprint != core.get("source_fingerprint") or row.catalog_fingerprint != core.get("catalog_fingerprint")
            or core.get("block_hashes") != [block.block_hash for block in blocks]
            or any(block.block_hash != block_checksum(block.snapshot) for block in blocks)):
        fail("The immutable dataset manifest or stored block metadata failed integrity verification.", "MANIFEST_CORRUPT", 409)
    for block in blocks:
        values = {"position": block.position, "date_from": block.date_from.isoformat(), "date_to": block.date_to.isoformat(),
            "source_fingerprint": block.source_fingerprint, "policy_fingerprint": block.policy_fingerprint,
            "coverage_fingerprint": block.coverage_fingerprint, "raw_fact_count": block.raw_fact_count}
        if any(block.snapshot.get(key) != value for key, value in values.items()):
            fail("A stored block's indexed metadata differs from its immutable content.", "MANIFEST_CORRUPT", 409)
    source_rows = list(session.scalars(select(ReviewedDatasetSource).where(ReviewedDatasetSource.dataset_id == row.id, ReviewedDatasetSource.store_id == store_id).order_by(ReviewedDatasetSource.source_id)))
    product_rows = list(session.scalars(select(ReviewedDatasetProduct).where(ReviewedDatasetProduct.dataset_id == row.id, ReviewedDatasetProduct.store_id == store_id).order_by(ReviewedDatasetProduct.product_id)))
    if ([item.snapshot for item in source_rows] != core["sources"] or [item.snapshot for item in product_rows] != core["products"]
            or any(item.source_id != item.snapshot.get("id") or item.source_version != item.snapshot.get("version") for item in source_rows)
            or any(any(getattr(item, key) != item.snapshot.get(key) for key in ("product_id", "sku", "unit", "identity_evidence_reference")) for item in product_rows)):
        fail("Stored source/product lineage differs from the immutable manifest.", "MANIFEST_CORRUPT", 409)
    assessed = session.scalar(select(ReviewedDatasetEvent).where(
        ReviewedDatasetEvent.dataset_id == row.id, ReviewedDatasetEvent.store_id == store_id,
        ReviewedDatasetEvent.action == "ASSESS", ReviewedDatasetEvent.version == 1))
    if (assessed is None or assessed.actor_user_id != row.actor_user_id
            or assessed.content_hash != digest(assessed.snapshot)
            or assessed.snapshot.get("manifest_hash") != row.manifest_hash
            or assessed.snapshot.get("counts") != core["counts"]
            or assessed.snapshot.get("blockers_total") != len(core["blockers"])):
        fail("The initial immutable assessment audit is missing or inconsistent.", "MANIFEST_CORRUPT", 409)
    return row, snapshots


def validate_reviewed_dataset(session, store_id, dataset_id, expected_hash, require_approved=True, settings=None):
    row, _ = _stored(session, store_id, dataset_id)
    if row.manifest_hash != expected_hash:
        fail("The approved manifest does not match this explicit training intent.", "MANIFEST_CONFLICT", 409)
    if require_approved and row.status != "APPROVED":
        fail("An explicit current ADMIN dataset approval is required before training.", "DATASET_NOT_APPROVED", 409)
    store = session.scalar(select(Store).where(Store.id == store_id))
    current = assemble_reviewed(session, store, row.selection, settings)
    if current["manifest_hash"] != row.manifest_hash:
        fail("Source facts, coverage or policy changed. Assess and approve a new immutable dataset.", "DATASET_STALE", 409)
    if current["blockers"] or not current["eligibility"]["can_train"]:
        fail("This dataset has source, coverage or history blockers; TEST/UNVERIFIED observations cannot train.", "DATASET_INELIGIBLE")
    approval = session.scalar(select(ReviewedDatasetEvent).where(ReviewedDatasetEvent.dataset_id == row.id, ReviewedDatasetEvent.store_id == store_id, ReviewedDatasetEvent.action == "APPROVE").order_by(ReviewedDatasetEvent.version.desc()).limit(1))
    if require_approved and approval is None:
        fail("The immutable approval audit is missing.", "MANIFEST_CORRUPT", 409)
    if approval and (approval.content_hash != digest(approval.snapshot)
            or approval.snapshot.get("manifest_hash") != row.manifest_hash
            or approval.snapshot.get("approved_version") != approval.version
            or approval.snapshot.get("review_acknowledged") is not True
            or approval.snapshot.get("unit_identity_acknowledged") is not True):
        fail("The immutable approval evidence failed content verification.", "MANIFEST_CORRUPT", 409)
    return {"id": row.id, "store_id": store_id, "manifest_hash": row.manifest_hash,
        "approved_version": approval.version if approval else None,
        "source_fingerprint": row.source_fingerprint, "catalog_fingerprint": row.catalog_fingerprint}


def load_reviewed_dataset(store_id, reviewed_dataset_id, session, settings=None):
    row, blocks = _stored(session, store_id, reviewed_dataset_id)
    admission = validate_reviewed_dataset(session, store_id, row.id, row.manifest_hash, settings=settings)
    rows = stitch_blocks(blocks, row.selection)
    records = [{"series_id": f"product:{item['product_id']}", "entity": str(item["product_id"]),
        "group": "category-not-used-without-asof-history", "date": item["local_date"], "target": item["quantity"]} for item in rows]
    frame = _dates(pd.DataFrame(records))  # The explicit float64 model-feature boundary.
    audit = audit_observations(frame, raw_records=row.snapshot["counts"]["raw_facts"])
    audit["warnings"] = list(dict.fromkeys(audit["warnings"] + WARNINGS))
    eligibility = assess_eligibility(frame, audit, settings or get_settings())
    manifest = {"dataset_type": ORIGIN, "label": LABEL, "store_id": store_id,
        "reviewed_dataset_id": row.id, "reviewed_manifest_hash": row.manifest_hash,
        "approval_version": admission["approved_version"], "contract_version": CONTRACT,
        "source_fingerprint": row.source_fingerprint, "catalog_fingerprint": row.catalog_fingerprint,
        "date_from": row.date_from.isoformat(), "date_to": row.date_to.isoformat(), "timezone": row.timezone,
        "products": row.snapshot["products"], "sources": row.snapshot["sources"], "block_hashes": row.snapshot["block_hashes"],
        "target_kind": "OBSERVED_SALES", "returns_policy": "SEPARATE_RETURN_EVENT_DATE", "release_support": RELEASE_SUPPORT,
        "precision": "Immutable Decimal strings retained in reviewed blocks; explicit float64 conversion only at ML boundary."}
    return Dataset(ORIGIN, frame, manifest, row.manifest_hash, audit, eligibility)
