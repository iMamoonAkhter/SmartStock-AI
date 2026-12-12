"""Pure verifier selection regressions; no database, service or fixture writes."""

from copy import deepcopy

import pytest

from app.core.database import Base
from scripts.verify_reviewed_dataset_flow import (
    capture_fixture_ids,
    exact_receipt_overlap,
    require,
)


def sale():
    return {"id": 41, "receipt_number": "SYNTHETIC-RECEIPT-41", "items": [{"id": 73}]}


def candidate(*, sale_id=41, item_id=73, invoice="SYNTHETIC-RECEIPT-41", category="EXPLICIT_RECEIPT_MAPPING"):
    return {"case_id": f"SYNTHETIC-{sale_id}-{item_id}-{invoice}",
            "imported": {"invoice_number": invoice},
            "pos": {"sale_id": sale_id, "item_id": item_id}, "category": category}


@pytest.mark.parametrize("reverse", [False, True])
def test_verifier_chooses_exact_native_pair_among_reordered_same_invoice_candidates(reverse):
    exact = candidate()
    cases = [candidate(sale_id=42, item_id=74, category="POSSIBLE_MATCH"),
             candidate(item_id=74, category="POSSIBLE_MATCH"),
             candidate(invoice="SYNTHETIC-OTHER-RECEIPT", category="POSSIBLE_MATCH"), exact]
    if reverse:
        cases.reverse()
    assert exact_receipt_overlap(cases, sale()) is exact
    assert exact["category"] == "EXPLICIT_RECEIPT_MAPPING"


@pytest.mark.parametrize("change", [{"invoice": "SYNTHETIC-OTHER-RECEIPT"}, {"sale_id": 42}, {"item_id": 74}])
def test_verifier_refuses_missing_exact_invoice_sale_or_item_pair(change):
    with pytest.raises(RuntimeError, match="Synthetic verification"):
        exact_receipt_overlap([candidate(**change)], sale())


def test_verifier_refuses_duplicate_native_matches_even_when_only_one_category_is_explicit():
    exact = candidate()
    duplicate = deepcopy(exact)
    duplicate["case_id"] = "SYNTHETIC-DUPLICATE"
    duplicate["category"] = "POSSIBLE_MATCH"
    with pytest.raises(RuntimeError, match="Synthetic verification"):
        exact_receipt_overlap([exact, duplicate], sale())


def test_verifier_does_not_filter_wrong_category_to_bypass_independent_api_assertion():
    wrong_category = candidate(category="POSSIBLE_MATCH")
    selected = exact_receipt_overlap([wrong_category], sale())
    assert selected is wrong_category
    with pytest.raises(RuntimeError, match="Synthetic verification"):
        require(selected["category"] == "EXPLICIT_RECEIPT_MAPPING")


class FixtureIdentifierReader:
    """Only SELECT is available; verify every query retains exact store scope."""

    def __init__(self, identifiers, stores):
        self.identifiers, self.stores, self.queried = identifiers, stores, []

    def scalars(self, statement):
        table = statement.get_final_froms()[0]
        assert statement.is_select
        assert list(statement.selected_columns) == [table.c.id]
        assert statement.whereclause.left is table.c.store_id
        assert set(statement.whereclause.right.value) == set(self.stores)
        self.queried.append(table.name)
        return self.identifiers[table.name]


def test_cleanup_recaptures_durable_failed_write_ids_without_replaying_mutation():
    expected = {name: set() for name in Base.metadata.tables}
    expected["sales_day_coverage"] = {1001}
    expected["sales_day_coverage_events"] = {2001}
    expected["sales_quality_write_intents"] = {3001}
    durable = {name: set(identifiers) for name, identifiers in expected.items()}
    durable["sales_day_coverage"].add(1002)
    durable["sales_day_coverage_events"].add(2002)
    durable["sales_quality_write_intents"].add(3002)
    reader = FixtureIdentifierReader(durable, stores={71, 72})
    capture_fixture_ids(reader, {71: "SYNTHETIC-UUID-A", 72: "SYNTHETIC-UUID-B"}, expected)
    assert expected == durable
    assert set(reader.queried) == {name for name, table in Base.metadata.tables.items() if "store_id" in table.c}
    assert len(reader.queried) == len(set(reader.queried))


def test_cleanup_recapture_rejects_disappearance_of_previously_owned_ids():
    expected = {name: set() for name in Base.metadata.tables}
    expected["sales_day_coverage"] = {1001}
    actual = {name: set() for name in Base.metadata.tables}
    reader = FixtureIdentifierReader(actual, stores={71})
    with pytest.raises(RuntimeError, match="Synthetic verification"):
        capture_fixture_ids(reader, {71: "SYNTHETIC-UUID-A"}, expected)
    assert expected["sales_day_coverage"] == {1001}
