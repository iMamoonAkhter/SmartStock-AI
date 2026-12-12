"""Clearly synthetic bounded series; no full public training in ordinary tests."""

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import func, select

from app.ml.data import (
    Dataset,
    DatasetError,
    _dates,
    assess_eligibility,
    audit_observations,
    canonical_json,
    checksum,
    dataset_manifest,
    describe,
    eligibility,
    load_favorita,
    load_store_history,
)
from app.ml.features import (
    BASELINES,
    FEATURE_NAMES,
    feature_row,
    fit_encoders,
    recursive_forecast,
    training_matrix,
)
from app.ml.pipeline import (
    chronological_splits,
    load_native_artifact,
    metrics,
    run_experiment,
    run_pipeline,
    select_candidate,
    validated_config,
)


def synthetic(days=120, series=2, *, missing=(), zero=False):
    records = []
    for entity in range(series):
        for offset in range(days):
            if offset in missing:
                continue
            day = date(2025, 1, 1) + timedelta(days=offset)
            target = 0.0 if zero else 10 + entity * 100 + offset * .125 + day.weekday() * .75
            records.append({"series_id": f"synthetic:{entity}", "date": day.isoformat(), "target": target,
                            "entity": str(entity), "group": "synthetic-category"})
    frame = _dates(pd.DataFrame(records, columns=["series_id", "date", "target", "entity", "group"]))
    quality = audit_observations(frame)
    return Dataset("store_history", frame, {"label": "SYNTHETIC TEST FIXTURE", "store_id": 999},
                   hashlib.sha256(canonical_json(records)).hexdigest(), quality, eligibility(quality))


@pytest.mark.parametrize("actual,predicted,expected", [
    ([1, 3], [2, 1], {"mae": 1.5, "rmse": np.sqrt(2.5), "wape": 75, "bias": -.5}),
    ([0, 0], [0, 2], {"mae": 1, "rmse": np.sqrt(2), "wape": None, "bias": 1}),
    ([.125, .375], [.25, .25], {"mae": .125, "rmse": .125, "wape": 50, "bias": 0}),
    ([5], [5], {"mae": 0, "rmse": 0, "wape": 0, "bias": 0}),
])
def test_hand_computable_metrics(actual, predicted, expected):
    result = metrics(actual, predicted)
    for key, value in expected.items():
        assert result[key] is None if value is None else result[key] == pytest.approx(value)
    assert result["observations"] == len(actual)


@pytest.mark.parametrize("actual,predicted", [([], []), ([1], []), ([[1]], [[1]]), ([float("nan")], [1]), ([1], [float("inf")]), ([-1], [1])])
def test_metrics_reject_invalid_observations(actual, predicted):
    with pytest.raises(DatasetError):
        metrics(actual, predicted)


@pytest.mark.parametrize("days,status,can_train", [(0, "UNAVAILABLE", False), (1, "INSUFFICIENT_DATA", False),
                                                  (29, "INSUFFICIENT_DATA", False), (30, "BASELINE_ONLY", True),
                                                  (89, "BASELINE_ONLY", True), (90, "XGBOOST_ELIGIBLE", True)])
def test_eligibility_thresholds_are_honest(days, status, can_train):
    result = synthetic(days).eligibility
    assert result["status"] == status
    assert result["can_train"] is can_train


def test_quality_preserves_fractional_targets_and_unknown_days():
    dataset = synthetic(100, missing=(40, 41))
    assert dataset.quality["observations"] == 196
    assert dataset.quality["missing_days"] == 4
    assert dataset.observations.target.dtype == np.dtype("float64")
    assert any(dataset.observations.target % 1 != 0)
    assert all(item["calendar_days"] == 100 for item in dataset.quality["series"])
    assert "never filled" in dataset.quality["warnings"][1]


def test_intermittent_zero_sales_are_disclosed():
    dataset = synthetic(zero=True)
    assert dataset.quality["zero_sale_rate"] == 1
    assert all(item["intermittent"] for item in dataset.quality["series"])


def test_eligibility_thresholds_can_be_more_conservative():
    quality = synthetic(100).quality
    settings = SimpleNamespace(ml_baseline_min_days=45, ml_xgboost_min_days=120)
    result = eligibility(quality, settings)
    assert result["status"] == "BASELINE_ONLY"
    assert result["thresholds"] == {"baseline_days": 45, "xgboost_days": 120}


def test_adapter_eligibility_rejects_disjoint_series_origins_before_queue():
    frame = synthetic().observations.copy()
    mask = frame.series_id == "synthetic:1"
    frame.loc[mask, "date"] = frame.loc[mask, "date"].map(lambda day: day + timedelta(days=150))
    result = assess_eligibility(frame, audit_observations(frame))
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["can_train"] is False


def test_adapter_eligibility_downgrades_gappy_feature_history_before_queue():
    dataset = synthetic(130, missing=tuple(range(9, 130, 10)))
    result = assess_eligibility(dataset.observations, dataset.quality)
    assert result["status"] == "BASELINE_ONLY"
    assert result["can_train"] is True


@pytest.mark.parametrize("field,value", [("date", "2025-02-30"), ("target", "NaN"), ("target", "inf"), ("target", "-0.1")])
def test_invalid_schema_targets_dates_rejected(field, value):
    frame = synthetic().observations.copy()
    frame[field] = frame[field].astype(object)
    frame.loc[0, field] = value
    with pytest.raises(DatasetError):
        _dates(frame)


def test_duplicate_series_date_and_missing_schema_rejected():
    frame = synthetic().observations
    with pytest.raises(DatasetError, match="duplicate"):
        _dates(pd.concat([frame, frame.iloc[:1]], ignore_index=True))
    with pytest.raises(DatasetError, match="columns"):
        _dates(frame.drop(columns="entity"))


def test_features_exclude_current_and_future_target_and_use_calendar_lags():
    origin = date(2025, 2, 1)
    history = {origin - timedelta(days=i): float(i) for i in range(1, 29)}
    identity = {"series_id": "A", "entity": "1", "group": "G"}
    encoders = {key: {value: 0} for key, value in identity.items()}
    original = feature_row(origin, history, identity, encoders)
    perturbed = feature_row(origin, history | {origin: 1e20, origin + timedelta(days=1): 1e25}, identity, encoders)
    assert original == perturbed
    assert original[10:14] == [1, 7, 14, 28]
    assert original[14] == 4  # shifted mean of 1..7
    assert original[15] == pytest.approx(2)
    assert len(original) == len(FEATURE_NAMES)


def test_calendar_gap_is_nan_lag_not_previous_observed_or_zero():
    day = date(2025, 2, 1)
    identity = {"series_id": "A", "entity": "1", "group": "G"}
    encoders = {key: {value: 0} for key, value in identity.items()}
    row = feature_row(day, {day - timedelta(days=2): 8.5}, identity, encoders)
    assert np.isnan(row[10])
    assert row[14] == 8.5


def test_training_features_never_cross_series():
    frame = synthetic(60).observations
    origin = frame.date.max()
    x, y, counts = training_matrix(frame, origin, fit_encoders(frame, origin))
    assert counts == {"synthetic:0": 32, "synthetic:1": 32}
    assert y[32] - y[0] == 100
    assert x[32, 10] - x[0, 10] == 100
    assert x[32, 14] - x[0, 14] == 100


def test_encoders_fit_past_only_unknown_entities_map_minus_one():
    dataset = synthetic()
    origin = date(2025, 2, 1)
    frame = dataset.observations.copy()
    frame.loc[frame.date > origin, "entity"] = "future-only"
    encoders = fit_encoders(frame, origin)
    assert "future-only" not in encoders["entity"]
    identity = {"series_id": "unseen", "entity": "future-only", "group": "unseen"}
    row = feature_row(origin, {}, identity, encoders)
    assert row[7:10] == [-1, -1, -1]


@pytest.mark.parametrize("candidate", BASELINES)
def test_baselines_fixed_origin_never_see_future_actuals(candidate):
    frame = synthetic().observations
    origin = date(2025, 4, 10)
    expected = recursive_forecast(frame, origin, candidate=candidate)
    changed = frame.copy()
    changed.loc[changed.date > origin, "target"] = 1e9
    assert recursive_forecast(changed, origin, candidate=candidate) == expected
    assert all(len(series) == 7 for series in expected.values())


def test_baseline_algorithms_and_sparse_fallback_are_explicit():
    frame = synthetic(45, series=1).observations
    origin = date(2025, 2, 7)
    history = frame.loc[frame.date <= origin]
    last = history.iloc[-1].target
    naive = recursive_forecast(frame, origin, candidate="last_observed")
    assert list(naive["synthetic:0"].values()) == [last] * 7
    moving = recursive_forecast(frame, origin, candidate="moving_average_7")
    mean = history.loc[history.date > origin - timedelta(days=7)].target.mean()
    assert list(moving["synthetic:0"].values()) == [mean] * 7
    seasonal = recursive_forecast(frame, origin, candidate="seasonal_naive_7")
    assert list(seasonal["synthetic:0"].values()) == history.iloc[-7:].target.tolist()


def test_xgb_recursive_features_use_prior_predictions_at_every_horizon():
    frame = synthetic().observations
    origin = date(2025, 4, 10)
    class PreviousPlusOne:
        def predict(self, values):
            return values[:, 10] + 1
    model = PreviousPlusOne()
    predictions = recursive_forecast(frame, origin, candidate="xgboost", model=model, encoders=fit_encoders(frame, origin))
    last = frame.loc[(frame.series_id == "synthetic:0") & (frame.date == origin)].target.iloc[0]
    assert list(predictions["synthetic:0"].values()) == [last + step for step in range(1, 8)]
    changed = frame.copy()
    changed.loc[changed.date > origin, "target"] *= 10000
    assert recursive_forecast(changed, origin, candidate="xgboost", model=model, encoders=fit_encoders(frame, origin)) == predictions


def test_negative_predictions_clipped_before_evaluation():
    dataset = synthetic()
    origin = date(2025, 4, 10)
    class Negative:
        def predict(self, values):
            return np.full(len(values), -2)
    predictions = recursive_forecast(dataset.observations, origin, candidate="xgboost", model=Negative(), encoders=fit_encoders(dataset.observations, origin))
    assert all(value == 0 for series in predictions.values() for value in series.values())


@pytest.mark.parametrize("horizon", [1, 14, 30])
def test_unimplemented_horizons_rejected(horizon):
    with pytest.raises(DatasetError, match="seven"):
        recursive_forecast(synthetic().observations, date(2025, 4, 1), candidate="last_observed", horizon=horizon)


def test_chronological_common_origins_and_untouched_final_test():
    dataset = synthetic()
    splits = chronological_splits(dataset)
    assert splits["validation_origins"] == ["2025-04-09", "2025-04-16"]
    assert splits["test_origin"] == "2025-04-23"
    assert [item["observed_labels"] for item in splits["origins"]] == [14, 14, 14]
    for earlier, later in zip(splits["origins"], splits["origins"][1:], strict=False):
        assert earlier["forecast_through"] == later["origin"]


def test_baseline_only_30_days_is_genuine_three_origin_evaluation():
    result, model, _ = run_experiment(synthetic(30))
    assert model is None
    assert set(result["metrics"]["test"]) == set(BASELINES)
    assert len(result["comparisons"]) == 42
    assert result["splits"]["origin_count"] == 3


def test_sparse_calendar_feature_windows_downgrade_to_baselines_not_fake_zero():
    dataset = synthetic(130, missing=tuple(range(9, 130, 10)))
    result, model, _ = run_experiment(dataset)
    assert model is None
    assert result["quality"]["missing_days"] > 0
    assert all(set(row["predictions"]) == set(BASELINES) for row in result["comparisons"])
    assert any("BASELINE ONLY" in warning for warning in result["warnings"])


def test_missing_future_labels_masked_identically_for_every_candidate():
    result, _, _ = run_experiment(synthetic(120, missing=(102, 116)))
    assert len(result["comparisons"]) == 38
    assert any(item["coverage"] < 1 for item in result["splits"]["origins"])
    for split in ("validation", "test"):
        counts = {value["observations"] for value in result["metrics"][split].values()}
        assert len(counts) == 1


def test_selection_validation_only_ties_prefer_simple_baseline():
    scores = {name: {"mae": 2} for name in [*BASELINES, "xgboost"]}
    assert select_candidate(scores)["candidate"] == "last_observed"
    scores["xgboost"]["mae"] = 1
    assert select_candidate(scores)["candidate"] == "xgboost"


def test_real_bounded_xgb_holdout_perturbation_cannot_change_selection_or_any_forecast():
    dataset = synthetic()
    first, _, _ = run_experiment(dataset)
    changed = synthetic()
    origin = date.fromisoformat(first["splits"]["test_origin"])
    changed.observations.loc[changed.observations.date > origin, "target"] *= 10000
    second, _, _ = run_experiment(changed)
    assert first["selection"] == second["selection"]
    assert first["metrics"]["validation"] == second["metrics"]["validation"]
    assert [row["predictions"] for row in first["comparisons"]] == [row["predictions"] for row in second["comparisons"]]
    assert first["metrics"]["test"] != second["metrics"]["test"]
    assert set(first["metrics"]["test"]) == {*BASELINES, "xgboost"}


@pytest.mark.parametrize("config", [{"horizon": 14}, {"n_jobs": 4}, {"n_estimators": 100000}, {"seed": 1}, {"evil": "x"}, {"preset": "full"}])
def test_cpu_and_hyperparameter_limits(config):
    with pytest.raises(DatasetError):
        validated_config(config)


def test_native_artifact_roundtrip_checksum_and_scoped_namespace(tmp_path, monkeypatch):
    dataset = synthetic()
    monkeypatch.setattr("app.ml.pipeline.load_dataset", lambda *args, **kwargs: dataset)
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    result = run_pipeline("store_history", 999, fingerprint=dataset.fingerprint, run_id="synthetic-native", settings=settings)
    artifact = result["artifact_manifest"]
    assert artifact["artifact_ref"] == "stores/999/synthetic-native/manifest.json"
    model, manifest = load_native_artifact(tmp_path, artifact["artifact_ref"], artifact["manifest_sha256"])
    assert model is not None
    assert manifest["activation_state"] == "EXPERIMENTAL_NOT_ACTIVATED"
    assert manifest["features"] == FEATURE_NAMES
    manifest_path = tmp_path / artifact["artifact_ref"]
    manifest_path.write_bytes(manifest_path.read_bytes() + b" ")
    with pytest.raises(DatasetError, match="manifest checksum"):
        load_native_artifact(tmp_path, artifact["artifact_ref"], artifact["manifest_sha256"])
    manifest_path.write_bytes(manifest_path.read_bytes()[:-1])
    origin = date.fromisoformat(result["splits"]["test_origin"])
    forecasts = recursive_forecast(dataset.observations, origin, candidate="xgboost", model=model, encoders=manifest["encoders"])
    for row in result["comparisons"]:
        if row["split"] == "test":
            assert forecasts[row["series_id"]][date.fromisoformat(row["date"])] == row["predictions"]["xgboost"]
    model_path = tmp_path / artifact["model_ref"]
    model_path.write_bytes(model_path.read_bytes() + b" ")
    with pytest.raises(DatasetError, match="checksum"):
        load_native_artifact(tmp_path, artifact["artifact_ref"], artifact["manifest_sha256"])


@pytest.mark.parametrize("reference", ["../manifest.json", "/etc/manifest.json", "stores/2/../../manifest.json", "other/run/manifest.json", "favorita/run/model.pkl"])
def test_untrusted_artifact_reference_rejected(tmp_path, reference):
    with pytest.raises(DatasetError):
        load_native_artifact(tmp_path, reference, "0" * 64)


def test_baseline_artifact_and_immutable_run_directory(tmp_path, monkeypatch):
    dataset = synthetic(45)
    monkeypatch.setattr("app.ml.pipeline.load_dataset", lambda *args, **kwargs: dataset)
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    result = run_pipeline("store_history", 999, run_id="baseline", settings=settings)
    artifact = result["artifact_manifest"]
    assert artifact["format"] == "baseline-json"
    assert artifact["model_ref"] is None
    model, _ = load_native_artifact(tmp_path, artifact["artifact_ref"], artifact["manifest_sha256"])
    assert model is None
    with pytest.raises(DatasetError, match="immutable"):
        run_pipeline("store_history", 999, run_id="baseline", settings=settings)


def test_changed_request_fingerprint_aborts_before_artifacts(tmp_path, monkeypatch):
    dataset = synthetic()
    monkeypatch.setattr("app.ml.pipeline.load_dataset", lambda *args, **kwargs: dataset)
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    with pytest.raises(DatasetError, match="changed"):
        run_pipeline("store_history", 999, fingerprint="stale", run_id="changed", settings=settings)
    assert not list(tmp_path.iterdir())


def test_worker_lease_callback_failure_aborts_before_artifact_publication(tmp_path, monkeypatch):
    dataset = synthetic()
    monkeypatch.setattr("app.ml.pipeline.load_dataset", lambda *args, **kwargs: dataset)
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    stages = []
    def progress(stage):
        stages.append(stage)
        if stage == "EVALUATING":
            raise DatasetError("Training permission or lease was lost.")
    with pytest.raises(DatasetError, match="lease"):
        run_pipeline("store_history", 999, run_id="lease-lost", settings=settings, progress=progress)
    assert stages[:3] == ["VALIDATING", "PREPROCESSING", "TRAINING"]
    assert not list(tmp_path.iterdir())


def make_public_zip(path, *, bad_schema=False, duplicate=False, fractional=True, gap=False):
    rows = ["id,date,store_nbr,family,sales,onpromotion"]
    identity = 0
    for offset in range(210):
        for store in (1, 2):
            for family in ("BREAD/BAKERY", "DAIRY"):
                identity += 1
                if gap and offset == 40 and store == 1 and family == "DAIRY":
                    continue
                day = date(2025, 1, 1) + timedelta(days=offset)
                rows.append(f"{identity},{day},{store},{family},{offset + .125 if fractional else offset},0")
    if duplicate:
        rows.append(rows[-1])
    if bad_schema:
        rows[0] = rows[0].replace("sales", "unlabeled")
    with ZipFile(path, "w") as archive:
        archive.writestr("train.csv", "\n".join(rows))
        for name in ("test.csv", "stores.csv", "transactions.csv", "oil.csv", "holidays_events.csv"):
            archive.writestr(name, "test.csv intentionally has no training labels\n")


def test_public_loader_fractional_coherent_subset_cache_and_fingerprint(tmp_path):
    archive = tmp_path / "public.zip"
    make_public_zip(archive)
    settings = SimpleNamespace(ml_favorita_path=archive, ml_staging_dir=tmp_path / "staging")
    before = checksum(archive)
    manifest = dataset_manifest("favorita", 1, settings=settings)
    assert manifest["eligibility"]["status"] == "AUDIT_REQUIRED"
    assert manifest["quality"]["observations"] is None
    dataset = load_favorita(settings)
    assert dataset.fingerprint == manifest["fingerprint"]
    assert dataset.quality["observations"] == 840
    assert dataset.quality["series_count"] == 4
    assert dataset.quality["missing_days"] == 0
    assert dataset.observations.target.iloc[0] == .125
    assert describe(load_favorita(settings)) == describe(dataset)
    assert checksum(archive) == before
    assert not (tmp_path / "train.csv").exists()
    assert "test.csv" in dataset.manifest["excluded"][0]


@pytest.mark.parametrize("changes", [{"bad_schema": True}, {"duplicate": True}, {"gap": True}])
def test_public_loader_rejects_invalid_schema_duplicates_and_missing_calendar(tmp_path, changes):
    archive = tmp_path / "public.zip"
    make_public_zip(archive, **changes)
    settings = SimpleNamespace(ml_favorita_path=archive, ml_staging_dir=tmp_path / "staging")
    with pytest.raises(DatasetError):
        load_favorita(settings)


def test_tampered_staging_cache_is_reaudited_not_trusted(tmp_path):
    archive = tmp_path / "public.zip"
    make_public_zip(archive)
    settings = SimpleNamespace(ml_favorita_path=archive, ml_staging_dir=tmp_path / "staging")
    first = load_favorita(settings)
    cache = next(settings.ml_staging_dir.glob("*.json"))
    value = json.loads(cache.read_text())
    value["payload"]["observations"][0]["target"] = 99999
    cache.write_text(json.dumps(value))
    assert load_favorita(settings).observations.target.tolist() == first.observations.target.tolist()


def test_missing_archive_honest_unavailable(tmp_path):
    settings = SimpleNamespace(ml_favorita_path=tmp_path / "absent.zip")
    result = dataset_manifest("favorita", 1, settings=settings)
    assert result["available"] is False
    assert result["eligibility"]["can_train"] is False


@pytest.mark.integration
def test_store_adapter_exact_decimal_provenance_scope_and_read_only(auth_world):
    from app.models import Category, Product
    from app.models.imports import DatasetImport, HistoricalSale

    w = auth_world
    categories = [Category(store_id=store.id, name="Synthetic ML fixture") for store in (w.store, w.other_store)]
    w.session.add_all(categories)
    w.session.flush()
    products = [Product(store_id=store.id, category_id=category.id, sku="SYNTHETIC-ML", name="Synthetic fixture", purchase_price=Decimal("1.00"), selling_price=Decimal("2.00"))
                for store, category in zip((w.store, w.other_store), categories, strict=True)]
    imports = [DatasetImport(store_id=store.id, import_type="sales", original_filename="synthetic-test.csv", file_checksum="a" * 64,
                             source_system="SYNTHETIC_TEST_ONLY", status="COMPLETED", columns=[], configuration={}, created_by_user_id=user.id)
               for store, user in ((w.store, w.admin), (w.other_store, w.outsider))]
    w.session.add_all([*products, *imports])
    w.session.flush()
    for index, (store, product, imported) in enumerate(zip((w.store, w.other_store), products, imports, strict=True)):
        for line, quantity in enumerate((Decimal("0.125"), Decimal("0.250")), start=1):
            w.session.add(HistoricalSale(store_id=store.id, product_id=product.id, sale_date=date(2025, 1, 1), invoice_number="SYNTHETIC",
                                         line_number=str(line), quantity=quantity + index * 100, unit_price=Decimal("2.00"), discount=Decimal("0.00"),
                                         promotion_active=False, source_system="SYNTHETIC_TEST_ONLY", source_kind="IMPORTED_HISTORY",
                                         dataset_import_id=imported.id, source_row_number=line + 1, value_hash=str(line) * 64))
    w.session.flush()
    before = [(sale.id, sale.quantity, sale.value_hash) for sale in w.session.scalars(select(HistoricalSale).where(HistoricalSale.store_id.in_([w.store.id, w.other_store.id])))]
    local = load_store_history(w.store.id, w.session)
    foreign = load_store_history(w.other_store.id, w.session)
    assert local.observations.target.tolist() == [.375]
    assert foreign.observations.target.tolist() == [200.375]
    assert local.manifest["source_import_ids"] == [imports[0].id]
    assert local.observations.group.tolist() == ["category-not-used-without-asof-history"]
    assert local.fingerprint != foreign.fingerprint
    assert local.quality["raw_records"] == 2
    assert local.eligibility["status"] == "INSUFFICIENT_DATA"
    assert [(sale.id, sale.quantity, sale.value_hash) for sale in w.session.scalars(select(HistoricalSale).where(HistoricalSale.store_id.in_([w.store.id, w.other_store.id])))] == before
    assert w.session.scalar(select(func.count()).select_from(HistoricalSale).where(HistoricalSale.store_id == w.store.id)) == 2


@pytest.mark.parametrize("store_id", [None, 0, -1, "1", True])
def test_store_scope_rejects_unverified_identifiers(store_id):
    with pytest.raises(DatasetError):
        load_store_history(store_id, object())
