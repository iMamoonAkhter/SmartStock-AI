"""Deterministic synthetic connector/CPU harness, never an operational model.

No database or HTTP request bypasses source classification here. The harness
supplies a Dataset directly and writes only into pytest's unique temp root.
"""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from test_reviewed_windows import blocks_for, rehash, selection

from app.ml import pipeline
from app.ml.data import (
    Dataset,
    DatasetError,
    _dates,
    assess_eligibility,
    audit_observations,
    canonical_json,
    describe,
)
from app.ml.features import (
    BASELINES,
    FEATURE_NAMES,
    feature_row,
    fit_encoders,
    training_matrix,
)
from app.ml.reviewed_data import RELEASE_SUPPORT, stitch_blocks
from app.ml.reviewed_runtime import dataset_identity
from app.schemas.ml import TrainingRequest
from app.services import ml


def synthetic_reviewed(*, days=140, pattern="period14"):
    periodic = [10, 20, 30, 40, 50, 60, 70, 150, 140, 130, 120, 110, 100, 90]
    records = [{"series_id": "product:123", "entity": "123", "group": "category-not-used-without-asof-history",
                "date": (date(2025, 1, 1) + timedelta(days=offset)).isoformat(),
                "target": .125 + (periodic[offset % 14] if pattern == "period14" else 10)} for offset in range(days)]
    frame = _dates(pd.DataFrame(records))
    quality = audit_observations(frame)
    fingerprint = hashlib.sha256(canonical_json(records)).hexdigest()
    provenance = {"label": "EXPLICIT SYNTHETIC reviewed connector engineering harness; not genuine sales",
                  "dataset_type": "reviewed_sales", "store_id": 999, "reviewed_dataset_id": 123,
                  "reviewed_manifest_hash": fingerprint, "approval_version": 2,
                  "contract_version": "smartstock.reviewed-observed-sales.v1", "source_fingerprint": "a" * 64,
                  "catalog_fingerprint": "b" * 64, "date_from": records[0]["date"], "date_to": records[-1]["date"],
                  "timezone": "Asia/Karachi", "products": [{"product_id": 123, "sku": "0000123", "unit": "litre"}],
                  "sources": [{"id": 42, "classification": "TEST", "label": "SYNTHETIC harness"}],
                  "block_hashes": ["c" * 64], "target_kind": "OBSERVED_SALES",
                  "returns_policy": "SEPARATE_RETURN_EVENT_DATE", "release_support": RELEASE_SUPPORT}
    return Dataset("reviewed_sales", frame, provenance, fingerprint, quality, assess_eligibility(frame, quality))


@pytest.mark.parametrize("identity", [None, {}, {"provenance": {}}, {"provenance": {"reviewed_dataset_id": True, "reviewed_manifest_hash": "a" * 64}},
                                     {"provenance": {"reviewed_dataset_id": 1, "reviewed_manifest_hash": "A" * 64}},
                                     {"provenance": {"reviewed_dataset_id": -1, "reviewed_manifest_hash": "a" * 64}}])
def test_worker_dataset_identity_is_explicit_positive_and_lowercase(identity):
    with pytest.raises(DatasetError):
        dataset_identity(identity)


def test_pinned_identity_has_no_latest_or_legacy_fallback():
    assert dataset_identity({"provenance": {"reviewed_dataset_id": 73, "reviewed_manifest_hash": "a" * 64}}) == (73, "a" * 64)
    for origin in ("store_history", "favorita"):
        with pytest.raises(ValueError):
            TrainingRequest(dataset_type=origin, reviewed_dataset_id=73, request_key="synthetic-explicit-origin", data_fingerprint="a" * 64)


@pytest.mark.parametrize("quantity", [.125, "1e-3", "NaN", "Infinity", "-0.125", "0.0001", "100000000000.000", True])
def test_reviewed_targets_require_exact_supported_nonnegative_decimal_strings(quantity):
    chosen = selection(days=1, product_ids=(1,))
    blocks = blocks_for(chosen)
    blocks[0]["rows"][0]["quantity"] = quantity
    rehash(blocks[0])
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)


def test_same_native_fact_cannot_be_repeated_across_calendar_cells_even_when_rehashed():
    chosen = selection(days=2, product_ids=(1,))
    blocks = blocks_for(chosen)
    blocks[0]["rows"][1]["source_lineage"][0]["id"] = blocks[0]["rows"][0]["source_lineage"][0]["id"]
    rehash(blocks[0])
    with pytest.raises(DatasetError):
        stitch_blocks(blocks, chosen)


def test_reviewed_features_keep_twenty_ordered_fields_calendar_lags_and_fractional_targets():
    dataset = synthetic_reviewed()
    frame = dataset.observations
    origin = frame.date.max()
    encoders = fit_encoders(frame, origin)
    matrix, targets, counts = training_matrix(frame, origin, encoders)
    assert matrix.shape == (112, 20) and targets.dtype == np.float64 and counts == {"product:123": 112}
    assert FEATURE_NAMES[10:] == ["lag_1", "lag_7", "lag_14", "lag_28", "mean_7", "std_7", "mean_14", "std_14", "mean_28", "std_28"]
    day = origin + timedelta(days=1)
    history = dict(zip(frame.date, frame.target, strict=True))
    identity = {key: frame.iloc[0][key] for key in ("series_id", "entity", "group")}
    before = feature_row(day, history, identity, encoders)
    history[day], history[day + timedelta(days=1)] = 999999, 999999
    assert feature_row(day, history, identity, encoders) == before
    assert before[10] == frame.iloc[-1].target and targets[0] % 1 == .125


@pytest.mark.parametrize("pattern,winner", [("constant", "last_observed"), ("period14", "xgboost")])
def test_authentic_bounded_cpu_evaluation_selects_validation_winner_without_hardcoding(pattern, winner):
    dataset = synthetic_reviewed(pattern=pattern)
    result, model, _ = pipeline.run_experiment(dataset)
    assert result["selection"]["candidate"] == winner
    assert {candidate["name"] for candidate in result["candidates"]} == {*BASELINES, "xgboost"}
    assert model is not None and model.n_features_in_ == 20
    origins = result["splits"]["origins"]
    assert [entry["split"] for entry in origins] == ["validation", "validation", "test"]
    assert len({entry["origin"] for entry in origins}) == 3
    for row in result["comparisons"]:
        assert date.fromisoformat(row["origin"]) < date.fromisoformat(row["date"])
    assert result["dataset"]["dataset_type"] == "reviewed_sales"
    assert result["dataset"]["provenance"]["sources"][0]["classification"] == "TEST"


def test_final_test_label_perturbation_changes_scores_without_changing_validation_selection_or_forecasts():
    dataset = synthetic_reviewed()
    first, _, _ = pipeline.run_experiment(dataset)
    changed = deepcopy(dataset)
    origin = date.fromisoformat(first["splits"]["test_origin"])
    changed.observations.loc[changed.observations.date > origin, "target"] *= 1000
    second, _, _ = pipeline.run_experiment(changed)
    assert first["selection"] == second["selection"] and first["metrics"]["validation"] == second["metrics"]["validation"]
    assert [row["predictions"] for row in first["comparisons"]] == [row["predictions"] for row in second["comparisons"]]
    assert first["metrics"]["test"] != second["metrics"]["test"]


@pytest.mark.parametrize("days,expected", [(29, False), (30, True), (89, True)])
def test_existing_history_minimums_are_not_reduced_for_reviewed_origin(days, expected):
    dataset = synthetic_reviewed(days=days)
    assert dataset.eligibility["can_train"] is expected
    assert dataset.eligibility["status"] != "XGBOOST_ELIGIBLE"


@pytest.mark.parametrize("dataset_id,guard", [(None, None), (123, None), (None, lambda: None)])
def test_new_origin_requires_server_publication_guard_before_any_loader_or_fit(monkeypatch, dataset_id, guard):
    monkeypatch.setattr(pipeline, "load_dataset", lambda *args, **kwargs: pytest.fail("No implicit dataset selection is permitted"))
    with pytest.raises(DatasetError, match="pinned approved dataset"):
        pipeline.run_pipeline("reviewed_sales", 999, reviewed_dataset_id=dataset_id, publication_guard=guard)


@pytest.fixture
def exported_reviewed(tmp_path, monkeypatch):
    dataset = synthetic_reviewed()
    monkeypatch.setattr(pipeline, "load_dataset", lambda origin, store, **kwargs: dataset)
    fences = []
    @contextmanager
    def fence():
        fences.append("entered")
        yield
        fences.append("published")
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    result = pipeline.run_pipeline("reviewed_sales", 999, reviewed_dataset_id=123, publication_guard=fence,
                                   fingerprint=dataset.fingerprint, run_id="17", settings=settings)
    assert fences == ["entered", "published"]
    run = SimpleNamespace(id=17, dataset_type="reviewed_sales", store_id=999, dataset_fingerprint=dataset.fingerprint,
                          dataset_snapshot=describe(dataset), configuration=pipeline.validated_config())
    return SimpleNamespace(result=result, run=run, settings=settings, root=tmp_path)


def test_authentic_reviewed_export_roundtrips_native_xgb_and_never_activates(exported_reviewed):
    w = exported_reviewed
    artifact = w.result["artifact_manifest"]
    model, stored = pipeline.load_native_artifact(w.root, artifact["artifact_ref"], artifact["manifest_sha256"])
    assert model is not None and stored["dataset_type"] == "reviewed_sales"
    assert stored["dataset_provenance"]["reviewed_dataset_id"] == 123
    assert stored["activation_state"] == "EXPERIMENTAL_NOT_ACTIVATED"
    assert ml.verified_artifact(w.run, artifact, w.settings)["store_id"] == 999


@pytest.mark.parametrize("tamper", ["products", "block_hashes", "source", "approval", "dependency", "configuration", "model"])
def test_rehashed_artifact_cannot_retarget_product_lineage_approval_or_environment(exported_reviewed, tamper):
    w = exported_reviewed
    artifact = dict(w.result["artifact_manifest"])
    path = w.root / artifact["artifact_ref"]
    stored = json.loads(path.read_bytes())
    if tamper == "products":
        stored["dataset_provenance"]["products"][0]["unit"] = "kg"
    elif tamper == "block_hashes":
        stored["dataset_provenance"]["block_hashes"] = ["f" * 64]
    elif tamper == "source":
        stored["dataset_provenance"]["sources"][0]["id"] += 1
    elif tamper == "approval":
        stored["dataset_provenance"]["approval_version"] += 1
    elif tamper == "dependency":
        stored["dependency_versions"]["xgboost"] = "wrong-version"
    elif tamper == "configuration":
        stored["hyperparameters"]["preset"] = "wrong-preset"
    else:
        model = w.root / artifact["model_ref"]
        model.write_bytes(model.read_bytes() + b" ")
    encoded = canonical_json(stored)
    path.write_bytes(encoded)
    artifact["manifest_sha256"] = hashlib.sha256(encoded).hexdigest()
    with pytest.raises(ml.MLInvalid):
        ml.verified_artifact(w.run, artifact, w.settings)
