"""Cache envelopes cannot bypass the source adapter's deterministic audit."""

import hashlib
import json
from datetime import date, timedelta
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.ml.data import canonical_json, load_favorita


def staged_public_data(tmp_path):
    archive = tmp_path / "synthetic-public.zip"
    rows = ["id,date,store_nbr,family,sales,onpromotion"]
    for offset in range(210):
        for store in (1, 2):
            for family in ("BREAD/BAKERY", "DAIRY"):
                day = date(2025, 1, 1) + timedelta(days=offset)
                rows.append(f"{len(rows)},{day},{store},{family},{offset + .125},0")
    with ZipFile(archive, "w") as target:
        target.writestr("train.csv", "\n".join(rows))
        for name in ("test.csv", "stores.csv", "transactions.csv", "oil.csv", "holidays_events.csv"):
            target.writestr(name, "SYNTHETIC TEST FIXTURE\n")
    settings = SimpleNamespace(ml_favorita_path=archive, ml_staging_dir=tmp_path / "staging")
    expected = load_favorita(settings)
    cache = next(settings.ml_staging_dir.glob("*.json"))
    return settings, cache, expected


@pytest.mark.parametrize("damage", ["missing_day", "missing_series", "foreign_entity", "misaligned_dates",
                                    "foreign_provenance", "wrong_coverage", "invalid_source_count", "manifest_list"])
def test_checksummed_cache_still_requires_exact_audited_source_subset(tmp_path, damage):
    settings, cache, expected = staged_public_data(tmp_path)
    envelope = json.loads(cache.read_text())
    payload = envelope["payload"]
    records = payload["observations"]
    if damage == "missing_day":
        records.pop(0)
    elif damage == "missing_series":
        payload["observations"] = [row for row in records if row["series_id"] != records[0]["series_id"]]
    elif damage == "foreign_entity":
        records[0]["entity"] = "999"
    elif damage == "misaligned_dates":
        key = records[0]["series_id"]
        for row in records:
            if row["series_id"] == key:
                row["date"] = (date.fromisoformat(row["date"]) + timedelta(days=1)).isoformat()
    elif damage == "foreign_provenance":
        payload["manifest"]["archive_sha256"] = "0" * 64
    elif damage == "wrong_coverage":
        payload["manifest"]["selected_rows"] = 1
    elif damage == "invalid_source_count":
        payload["manifest"]["source_training_rows"] = True
    else:
        payload["manifest"] = []
    # A valid envelope checksum authenticates its bytes, not its schema or lineage.
    envelope["sha256"] = hashlib.sha256(canonical_json(payload)).hexdigest()
    cache.write_text(json.dumps(envelope))
    actual = load_favorita(settings)
    assert actual.observations.to_dict("records") == expected.observations.to_dict("records")
    assert actual.manifest == expected.manifest
    assert actual.quality == expected.quality
