"""Pure Phase 10 multiwindow contracts; fixtures are explicitly synthetic.

These tests do not approve sources or open a production training path. They
validate exact block/cell tiling and immutable checksums before model admission.
"""

import copy
import hashlib
import json
from datetime import date, timedelta

import pytest

from app.ml.data import DatasetError
from app.ml.reviewed_data import block_checksum, stitch_blocks


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def selection(*, days=140, product_ids=(1, 2)):
    start = date(2026, 1, 1)
    return {"date_from": start.isoformat(), "date_to": (start + timedelta(days=days - 1)).isoformat(),
            "source_ids": [41], "products": [{"product_id": key, "sku": f"SYNTHETIC-000{key}", "unit": "litre",
                                                "identity_evidence_reference": "fixture://SYNTHETIC-historical-unit-evidence"} for key in product_ids]}


def blocks_for(chosen):
    start, end = date.fromisoformat(chosen["date_from"]), date.fromisoformat(chosen["date_to"])
    blocks, first = [], start
    while first <= end:
        last = min(first + timedelta(days=30), end)
        rows = []
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            for product in chosen["products"]:
                fact_id = 100000 + (day - start).days * 100 + product["product_id"]
                rows.append({"local_date": day.isoformat(), "product_id": product["product_id"], "sku": product["sku"],
                             "unit": product["unit"], "quantity": "0.125", "observed_kind": "OBSERVED_SALES",
                             "coverage_status": "VERIFIED_COMPLETE", "coverage_id": 200000 + (day - start).days,
                             "coverage_version": 1, "source_fingerprint": canonical_hash(["synthetic-day", day.isoformat()]),
                             "source_lineage": [{"kind": "IMPORT", "id": fact_id, "source_system": "EXPLICIT_SYNTHETIC_TEST_FEED",
                                                  "quantity": "0.125", "included": True, "exclusion_reasons": []}],
                             "pos_return_quantity": "0.000", "blockers": [], "warnings": ["SYNTHETIC fixture only; not genuine retail evidence."]})
        block = {"position": len(blocks) + 1, "date_from": first.isoformat(), "date_to": last.isoformat(),
                 "source_fingerprint": canonical_hash(["synthetic-source", first.isoformat(), last.isoformat()]),
                 "policy_fingerprint": canonical_hash(["SYNTHETIC-policy", 1]),
                 "coverage_fingerprint": canonical_hash(["synthetic-coverage", first.isoformat(), last.isoformat()]),
                 "raw_fact_count": len(rows), "rows": rows}
        block["block_hash"] = canonical_hash(block)
        blocks.append(block)
        first = last + timedelta(days=1)
    return blocks


def rehash(block):
    block["block_hash"] = canonical_hash({key: value for key, value in block.items() if key != "block_hash"})


def test_140_days_use_five_exact_blocks_without_silent_31_day_truncation():
    chosen = selection()
    blocks = blocks_for(chosen)
    assert [(date.fromisoformat(item["date_to"]) - date.fromisoformat(item["date_from"])).days + 1 for item in blocks] == [31, 31, 31, 31, 16]
    frozen = copy.deepcopy(blocks)
    rows = stitch_blocks(blocks, chosen)
    assert len(rows) == 280
    assert len({(row["local_date"], row["product_id"]) for row in rows}) == 280
    assert {row["quantity"] for row in rows} == {"0.125"}
    assert rows[0]["local_date"] == chosen["date_from"] and rows[-1]["local_date"] == chosen["date_to"]
    assert blocks == frozen


@pytest.mark.parametrize("days,expected_lengths", [(31, [31]), (32, [31, 1]), (62, [31, 31]), (63, [31, 31, 1]), (93, [31, 31, 31]), (366, [31] * 11 + [25])])
def test_exact_window_seams_cover_every_calendar_day_once(days, expected_lengths):
    chosen = selection(days=days, product_ids=(1,))
    blocks = blocks_for(chosen)
    assert [(date.fromisoformat(item["date_to"]) - date.fromisoformat(item["date_from"])).days + 1 for item in blocks] == expected_lengths
    rows = stitch_blocks(blocks, chosen)
    assert len(rows) == days and len({row["local_date"] for row in rows}) == days


@pytest.mark.parametrize("corruption", ["missing_block", "duplicate_block", "out_of_order", "duplicate_position", "missing_seam_day", "overlapping_seam", "short_internal_block", "bad_final_date"])
def test_missing_duplicate_reordered_or_overlapping_blocks_are_refused(corruption):
    chosen = selection()
    blocks = blocks_for(chosen)
    if corruption == "missing_block":
        blocks.pop(1)
    elif corruption == "duplicate_block":
        blocks.insert(1, copy.deepcopy(blocks[0]))
    elif corruption == "out_of_order":
        blocks[0], blocks[1] = blocks[1], blocks[0]
    elif corruption == "duplicate_position":
        blocks[1]["position"] = blocks[0]["position"]
    elif corruption == "missing_seam_day":
        blocks[1]["date_from"] = (date.fromisoformat(blocks[1]["date_from"]) + timedelta(days=1)).isoformat()
    elif corruption == "overlapping_seam":
        blocks[1]["date_from"] = blocks[0]["date_to"]
    elif corruption == "short_internal_block":
        blocks[0]["date_to"] = (date.fromisoformat(blocks[0]["date_to"]) - timedelta(days=1)).isoformat()
    else:
        blocks[-1]["date_to"] = (date.fromisoformat(blocks[-1]["date_to"]) + timedelta(days=1)).isoformat()
    for block in blocks:
        rehash(block)
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)


@pytest.mark.parametrize("corruption", ["missing_product_day", "duplicate_product_day", "foreign_product", "outside_day", "wrong_sku", "wrong_unit"])
def test_every_cell_keeps_exact_selected_product_day_identity(corruption):
    chosen = selection()
    blocks = blocks_for(chosen)
    row = blocks[1]["rows"][0]
    if corruption == "missing_product_day":
        blocks[1]["rows"].pop(0)
    elif corruption == "duplicate_product_day":
        blocks[1]["rows"].append(copy.deepcopy(row))
    elif corruption == "foreign_product":
        row["product_id"] = 9999
    elif corruption == "outside_day":
        row["local_date"] = chosen["date_from"]
    elif corruption == "wrong_sku":
        row["sku"] = "A-DIFFERENT-PRODUCT-IDENTITY"
    else:
        row["unit"] = "kg"
    rehash(blocks[1])
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)


def test_unknown_cells_remain_null_in_structural_stitching_without_zero_imputation():
    chosen = selection(days=31, product_ids=(1,))
    blocks = blocks_for(chosen)
    row = blocks[0]["rows"][7]
    row.update(quantity=None, observed_kind="UNKNOWN", coverage_status="UNKNOWN", coverage_id=None, coverage_version=0,
               source_lineage=[], blockers=[{"code": "COVERAGE_UNKNOWN", "message": "No verified daily evidence", "local_date": row["local_date"], "product_id": row["product_id"]}])
    rehash(blocks[0])
    rows = stitch_blocks(blocks, chosen)
    assert rows[7]["quantity"] is None and rows[7]["observed_kind"] == "UNKNOWN"


@pytest.mark.parametrize("tamper", ["quantity", "lineage", "source_fingerprint", "coverage_version", "policy_fingerprint"])
def test_a_mutated_block_requires_a_new_content_hash(tamper):
    chosen = selection()
    blocks = blocks_for(chosen)
    if tamper == "quantity":
        blocks[0]["rows"][0]["quantity"] = "0.126"
    elif tamper == "lineage":
        blocks[0]["rows"][0]["source_lineage"][0]["id"] += 1
    elif tamper == "coverage_version":
        blocks[0]["rows"][0]["coverage_version"] = 2
    else:
        blocks[0][tamper] = "f" * 64
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)


def test_block_hash_is_independently_recomputable_and_insensitive_to_key_insertion_order():
    block = blocks_for(selection(days=31))[0]
    expected = block["block_hash"]
    assert block_checksum(block) == expected
    reordered = {key: value for key, value in reversed(list(block.items()))}
    assert block_checksum(reordered) == expected
    assert block_checksum(json.loads(json.dumps(block))) == expected


@pytest.mark.parametrize("facts,accepted", [(5000, True), (5001, False), (-1, False), (True, False)])
def test_per_block_native_fact_limit_is_hard_and_never_silently_truncated(facts, accepted):
    chosen = selection(days=31, product_ids=(1,))
    blocks = blocks_for(chosen)
    blocks[0]["raw_fact_count"] = facts
    rehash(blocks[0])
    if accepted:
        assert len(stitch_blocks(blocks, chosen)) == 31
    else:
        with pytest.raises(DatasetError):
            stitch_blocks(blocks, chosen)


def test_complete_horizon_fact_limit_is_enforced_across_all_windows():
    chosen = selection(days=341, product_ids=(1,))
    blocks = blocks_for(chosen)
    for block in blocks:
        block["raw_fact_count"] = 5000
        rehash(block)
    assert len(blocks) == 11
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)
