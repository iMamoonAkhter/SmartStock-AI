"""Synthetic, SQL-free operational-release and recursive serving evidence."""

import copy
import hashlib
import json
import math
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.ml.data import (
    Dataset,
    DatasetError,
    _dates,
    assess_eligibility,
    audit_observations,
    canonical_json,
)
from app.ml.features import FEATURE_NAMES, feature_row
from app.ml.pipeline import run_experiment, save_artifact, validated_config
from app.ml.serving import (
    ReleasePolicy,
    forecast_release,
    load_release,
    numerical_json_equal,
    publish_release,
    review_evaluation,
    validate_release_dataset,
)


def synthetic(*, shape="period14", days=140, store_id=999):
    rows = []
    for entity in (1, 2):
        for offset in range(days):
            day = date(2026, 6, 1) + timedelta(days=offset)
            target = {"period14": 5 + 2 * (offset % 14) + 7 * entity + .125,
                      "constant": 5.125, "period7": 10 + (offset % 7) * 2,
                      "alternating": 10 + 4 * (offset % 2), "zero": 0.0}[shape]
            rows.append({"series_id": f"product:{entity}", "entity": str(entity),
                         "group": "category-not-used-without-asof-history", "date": day.isoformat(), "target": target})
    frame = _dates(pd.DataFrame(rows))
    quality = audit_observations(frame)
    return Dataset("store_history", frame, {"label": "SYNTHETIC SERVING TEST ONLY", "store_id": store_id},
                   hashlib.sha256(canonical_json(rows)).hexdigest(), quality, assess_eligibility(frame, quality))


def evaluated(tmp_path, *, shape="period14", days=140):
    dataset = synthetic(shape=shape, days=days)
    evaluation, model, encoders = run_experiment(dataset)
    settings = SimpleNamespace(ml_artifact_dir=tmp_path)
    source = save_artifact(dataset=dataset, store_id=999, run_id=42, config=validated_config(),
                           model=model, encoders=encoders, result=evaluation, settings=settings)
    return SimpleNamespace(dataset=dataset, evaluation=evaluation, source=source, settings=settings,
                           cutoff=max(dataset.observations.date), root=tmp_path)


def publish(world, **overrides):
    values = {"store_id": 999, "release_id": "reviewed-release", "source_version_id": 23, "source_run_id": 42,
              "source_manifest": world.source, "evaluation": world.evaluation, "cutoff": world.cutoff,
              "as_of_date": world.cutoff + timedelta(days=1), "product_ids": [1, 2],
              "review_acknowledged": True, "settings": world.settings}
    values.update(overrides)
    return publish_release(world.dataset, **values)


@pytest.fixture(scope="module")
def native_world(tmp_path_factory):
    world = evaluated(tmp_path_factory.mktemp("serving-native"))
    assert world.evaluation["selection"]["candidate"] == "xgboost"
    world.release = publish(world)
    return world


@pytest.mark.parametrize("shape,winner", [("constant", "last_observed"), ("period7", "seasonal_naive_7"),
                                         ("alternating", "moving_average_7"), ("zero", "last_observed")])
def test_selected_baselines_publish_real_rules_and_exact_source_without_fake_model(tmp_path, shape, winner):
    world = evaluated(tmp_path, shape=shape, days=35)
    assert world.evaluation["selection"]["candidate"] == winner
    release = publish(world)
    assert release["format"] == "baseline-json"
    assert release["baseline_rule"] == winner
    assert release["model_ref"] is None and release["model_sha256"] is None
    assert not (tmp_path / release["artifact_ref"]).with_name("model.json").exists()
    model, loaded = load_release(tmp_path, release["artifact_ref"], release["manifest_sha256"])
    assert model is None
    points = forecast_release(world.dataset, model, loaded)
    assert len(points) == 14
    assert {row["date"] for row in points} == {(world.cutoff + timedelta(days=step)).isoformat() for step in range(1, 8)}
    assert all(Decimal(row["predicted_quantity"]) >= 0 for row in points)
    assert all(len(row["predicted_quantity"].split(".")[1]) == 3 for row in points)


def test_baseline_winner_is_not_replaced_by_available_evaluated_xgboost(tmp_path):
    world = evaluated(tmp_path, shape="constant", days=100)
    assert world.source["format"] == "xgboost-json"
    assert world.evaluation["selection"]["candidate"] == "last_observed"
    release = publish(world)
    assert release["format"] == "baseline-json"
    assert release["model_ref"] is None
    assert release["selected_candidate"] == "last_observed"


def test_native_refit_uses_all_allowed_cutoff_rows_and_preserves_old_holdout(native_world, monkeypatch):
    from app.ml import serving

    world = native_world
    before = canonical_json(world.evaluation)
    old_manifest = (world.root / world.source["artifact_ref"]).read_bytes()
    seen = []
    original = serving.training_matrix

    def record(frame, cutoff, encoders):
        seen.append((max(frame.date), cutoff, copy.deepcopy(encoders)))
        return original(frame, cutoff, encoders)

    monkeypatch.setattr(serving, "training_matrix", record)
    release = publish(world, release_id="independent-full-refit")
    assert seen == [(world.cutoff, world.cutoff, world.source["encoders"])]
    assert release["training_feature_rows"] == 2 * (140 - 28)
    assert release["training_feature_rows_by_series"] == {"product:1": 112, "product:2": 112}
    assert release["cutoff"] == world.cutoff.isoformat()
    assert release["fit_policy"].endswith("no historical holdout rescoring.")
    assert canonical_json(world.evaluation) == before
    assert (world.root / world.source["artifact_ref"]).read_bytes() == old_manifest
    assert release["model_ref"].startswith("releases/stores/999/")
    assert release["model_ref"] != world.source["model_ref"]
    loaded, manifest = load_release(world.root, release["artifact_ref"], release["manifest_sha256"])
    assert loaded.n_features_in_ == 20
    assert loaded.get_params()["n_jobs"] == 1
    assert loaded.get_params()["device"] == "cpu"
    assert manifest["features"] == FEATURE_NAMES
    assert manifest["encoders"] == world.source["encoders"]


def test_recursive_day_two_and_seven_reuse_exact_phase6_feature_order_and_predictions(native_world):
    world = native_world
    _, manifest = load_release(world.root, world.release["artifact_ref"], world.release["manifest_sha256"])
    seen = []

    class IncrementPrevious:
        def predict(self, values):
            seen.append(values[0].copy())
            return values[:, 10] + 1.125

    points = forecast_release(world.dataset, IncrementPrevious(), manifest)
    group = world.dataset.observations.loc[world.dataset.observations.series_id == "product:1"]
    history = dict(zip(group.date, group.target, strict=True))
    identity = {column: str(group.iloc[0][column]) for column in ("series_id", "entity", "group")}
    expected = []
    for step in range(1, 8):
        day = world.cutoff + timedelta(days=step)
        features = feature_row(day, history, identity, manifest["encoders"])
        np.testing.assert_array_equal(seen[step - 1], features)
        prediction = float(features[10]) + 1.125
        expected.append(prediction)
        history[day] = prediction
    assert seen[1][10] == expected[0]
    assert seen[6][10] == expected[5]
    assert seen[6][14] == pytest.approx(np.mean([history[world.cutoff + timedelta(days=step)] for step in range(7)]))
    assert [Decimal(row["predicted_quantity"]) for row in points[:7]] == [Decimal(str(value)).quantize(Decimal(".001")) for value in expected]


@pytest.mark.parametrize("horizon", [1, 14, 30, True, 7.0, "7"])
def test_unevaluated_horizons_refused(native_world, horizon):
    with pytest.raises(DatasetError, match="seven-day"):
        forecast_release(native_world.dataset, None, native_world.release, horizon=horizon)


@pytest.mark.parametrize("value,expected", [(-5.0, "0.000"), (.125, "0.125"), (1.2345, "1.235"), (0.0005, "0.001")])
def test_decimal_boundary_clipping_and_half_up_fractional_units(native_world, value, expected):
    class Fixed:
        def predict(self, values):
            return np.full(len(values), value)

    points = forecast_release(native_world.dataset, Fixed(), native_world.release)
    assert {point["predicted_quantity"] for point in points} == {expected}


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 1e12, 1e100])
def test_nonfinite_or_decimal_overflow_forecasts_fail_safely(native_world, value):
    class Fixed:
        def predict(self, values):
            return np.full(len(values), value)

    with pytest.raises(DatasetError):
        forecast_release(native_world.dataset, Fixed(), native_world.release)


@pytest.mark.parametrize("change", ["public", "foreign", "missing_day", "future_day", "missing_cutoff", "unknown_product", "identity"])
def test_release_dataset_public_foreign_gaps_future_and_unknown_codes_rejected(change):
    dataset = synthetic()
    cutoff = max(dataset.observations.date)
    if change == "public":
        dataset.dataset_type = "favorita"
    elif change == "foreign":
        dataset.manifest["store_id"] = 123
    elif change == "missing_day":
        dataset.observations = dataset.observations.drop(index=35)
    elif change == "future_day":
        dataset.observations.loc[dataset.observations.index[-1], "date"] = cutoff + timedelta(days=1)
    elif change == "missing_cutoff":
        dataset.observations = dataset.observations.loc[dataset.observations.date < cutoff]
    elif change == "unknown_product":
        dataset.observations.loc[dataset.observations.series_id == "product:2", "series_id"] = "public:family:2"
    else:
        dataset.observations.loc[dataset.observations.series_id == "product:2", "entity"] = "1"
    with pytest.raises(DatasetError):
        validate_release_dataset(dataset, store_id=999, cutoff=cutoff, as_of_date=cutoff + timedelta(days=1), product_ids=[1, 2])


@pytest.mark.parametrize("products", [[1], [1, 2, 3], [True, 2], ["1", 2], [0, 2]])
def test_catalog_products_cannot_silently_disappear(products):
    dataset = synthetic()
    cutoff = max(dataset.observations.date)
    with pytest.raises(DatasetError):
        validate_release_dataset(dataset, store_id=999, cutoff=cutoff, as_of_date=cutoff + timedelta(days=1), product_ids=products)


@pytest.mark.parametrize("age", [-1, 0, 2, 8])
def test_stale_or_partial_local_cutoff_rejected(age):
    dataset = synthetic()
    cutoff = max(dataset.observations.date)
    with pytest.raises(DatasetError):
        validate_release_dataset(dataset, store_id=999, cutoff=cutoff, as_of_date=cutoff + timedelta(days=age))


def test_freshness_policy_is_explicit_and_preserves_original_output_dates():
    dataset = synthetic()
    cutoff = max(dataset.observations.date)
    qa = validate_release_dataset(dataset, store_id=999, cutoff=cutoff, as_of_date=cutoff + timedelta(days=2),
                                  policy=ReleasePolicy(max_source_age_days=2))
    assert qa["forecast_from"] == (cutoff + timedelta(days=1)).isoformat()
    assert qa["source_age_days"] == 2


@pytest.mark.parametrize("kwargs", [{"max_source_age_days": 0}, {"max_source_age_days": True}, {"min_history_days": 29},
                                   {"min_history_days": 366}, {"max_wape": float("nan")}, {"max_wape": 201},
                                   {"max_abs_bias_ratio": -1}, {"max_abs_bias_ratio": True}])
def test_invalid_release_policy_rejected(kwargs):
    with pytest.raises(DatasetError):
        ReleasePolicy(**kwargs)


def test_store_local_dates_are_explicit_not_datetime_or_string():
    dataset = synthetic()
    cutoff = max(dataset.observations.date)
    with pytest.raises(DatasetError):
        validate_release_dataset(dataset, store_id=999, cutoff=datetime(2026, 10, 18), as_of_date=cutoff + timedelta(days=1))
    with pytest.raises(DatasetError):
        validate_release_dataset(dataset, store_id=999, cutoff=cutoff, as_of_date="2026-10-19")


def test_accuracy_and_stockout_risk_acknowledgement_required(native_world):
    with pytest.raises(DatasetError, match="explicitly review"):
        review_evaluation(native_world.evaluation, native_world.source, native_world.dataset)


@pytest.mark.parametrize("change", ["selected_by_test", "feature_order", "fingerprint", "metric", "comparison", "missing_label", "dependency", "encoder", "encoder_remap", "missing_encoders"])
def test_frozen_evaluation_and_lineage_cannot_be_substituted(native_world, change):
    world = native_world
    result, source = copy.deepcopy(world.evaluation), copy.deepcopy(world.source)
    if change == "selected_by_test":
        result["selection"]["candidate"] = "last_observed"
        source["selection"] = result["selection"]
    elif change == "feature_order":
        source["features"] = list(reversed(FEATURE_NAMES))
    elif change == "fingerprint":
        source["fingerprint"] = "0" * 64
    elif change == "metric":
        source["metrics"]["validation"]["xgboost"]["mae"] += 1
        result["metrics"] = source["metrics"]
    elif change == "comparison":
        result["comparisons"][0]["actual"] += 1
    elif change == "missing_label":
        result["comparisons"].pop()
    elif change == "dependency":
        source["dependency_versions"]["xgboost"] = "0.0.invalid"
    elif change == "encoder":
        source["encoders"]["series_id"]["product:2"] = 0
    elif change == "encoder_remap":
        source["encoders"]["series_id"] = {"product:1": 1, "product:2": 0}
    else:
        source["encoders"] = {}
    with pytest.raises(DatasetError):
        review_evaluation(result, source, world.dataset, review_acknowledged=True)


def test_quality_gates_predeclared_and_per_product_bias_visible(native_world):
    world = native_world
    qa = review_evaluation(world.evaluation, world.source, world.dataset, review_acknowledged=True)
    assert qa["policy"]["max_wape"] == 50.0
    assert qa["policy"]["max_abs_bias_ratio"] == .25
    assert qa["missing_evaluation_labels"] == 0
    assert {item["product_id"] for item in qa["per_product"]} == {1, 2}
    assert all(item["test"]["observations"] == 7 and item["validation"]["observations"] == 14 for item in qa["per_product"])
    assert all("bias" in item["test"] for item in qa["per_product"])
    with pytest.raises(DatasetError, match="quality gate"):
        review_evaluation(world.evaluation, world.source, world.dataset, policy=ReleasePolicy(max_wape=0), review_acknowledged=True)
    with pytest.raises(DatasetError, match="bias quality gate"):
        review_evaluation(world.evaluation, world.source, world.dataset, policy=ReleasePolicy(max_abs_bias_ratio=0), review_acknowledged=True)


@pytest.mark.parametrize("left,right,expected", [
    ({"score": 1.2345678901234567}, {"score": 1.2345678901234565}, True),
    ({"score": 1.2345678901234567}, {"score": 1.234568}, False),
    ({"score": 1.0}, {"score": "1.0"}, False),
    ({"score": 1.0}, {"score": True}, False),
    ({"score": None}, {"score": 0.0}, False),
    ({"score": 1.0}, {"score": 1.0, "extra": 0}, False),
    ([1.0, 2.0], [2.0, 1.0], False),
    ([1.0], [1.0, 2.0], False),
    (float("nan"), float("nan"), False),
    (float("inf"), float("inf"), False),
    (10**20, 10**20 + 1, False),
])
def test_numeric_json_matcher_only_permits_tiny_finite_double_roundtrips(left, right, expected):
    assert numerical_json_equal(left, right) is expected


def test_mysql_style_double_roundtrip_preserves_frozen_evaluation_qa(native_world):
    world = native_world

    def adjacent(value):
        if isinstance(value, dict):
            return {key: adjacent(item) for key, item in value.items()}
        if isinstance(value, list):
            return [adjacent(item) for item in value]
        if isinstance(value, float):
            return math.nextafter(value, math.inf)
        return value

    result = copy.deepcopy(world.evaluation)
    result["metrics"] = adjacent(result["metrics"])
    result["comparisons"] = adjacent(result["comparisons"])
    qa = review_evaluation(result, world.source, world.dataset, review_acknowledged=True)
    assert qa["selected_candidate"] == world.source["selection"]["candidate"]
    assert qa["validation_comparison"] == world.source["metrics"]["validation"]
    assert qa["selected_test"] == world.source["metrics"]["test"][qa["selected_candidate"]]


def test_tiny_database_copy_change_cannot_reselect_a_validation_tie(tmp_path):
    world = evaluated(tmp_path, shape="constant", days=35)
    assert world.source["selection"]["candidate"] == "last_observed"
    result = copy.deepcopy(world.evaluation)
    result["metrics"]["validation"]["last_observed"]["mae"] = 1e-13
    # Re-selecting on that tiny DB numerical copy would choose another tied
    # baseline. The authoritative immutable artifact must retain the old tie.
    qa = review_evaluation(result, world.source, world.dataset, review_acknowledged=True)
    assert qa["selected_candidate"] == "last_observed"


def test_database_copy_tolerance_cannot_relax_fixed_artifact_quality_gate(native_world):
    world = native_world
    candidate = world.source["selection"]["candidate"]
    boundary = math.nextafter(world.source["metrics"]["test"][candidate]["wape"], -math.inf)
    result = copy.deepcopy(world.evaluation)
    result["metrics"]["test"][candidate]["wape"] = boundary
    with pytest.raises(DatasetError, match="Pooled test fails"):
        review_evaluation(result, world.source, world.dataset, policy=ReleasePolicy(max_wape=boundary), review_acknowledged=True)


@pytest.mark.parametrize("reference", ["../manifest.json", "/tmp/manifest.json", "stores/999/42/manifest.json", "favorita/7/manifest.json",
                                      "releases/stores/999/../42/manifest.json", "releases\\stores\\999\\42\\manifest.json",
                                      "releases/stores/0/42/manifest.json", "releases/stores/999/42/model.pkl"])
def test_untrusted_or_evaluation_artifact_paths_not_served(tmp_path, reference):
    with pytest.raises(DatasetError):
        load_release(tmp_path, reference, "0" * 64)


def test_release_directory_is_immutable_without_overwriting_existing_data(native_world):
    world = native_world
    before = (world.root / world.release["artifact_ref"]).read_bytes()
    with pytest.raises(DatasetError, match="cannot be overwritten"):
        publish(world)
    assert (world.root / world.release["artifact_ref"]).read_bytes() == before
    assert not list((world.root / world.release["artifact_ref"]).parent.parent.glob(".reviewed-release-*/"))


@pytest.mark.parametrize("target", ["manifest.json", "source.json", "model.json"])
def test_tampered_manifest_source_or_native_hash_fails(tmp_path, native_world, target):
    import shutil

    world = native_world
    relative = world.release["artifact_ref"]
    source_dir = (world.root / relative).parent
    destination = (tmp_path / relative).parent
    shutil.copytree(source_dir, destination)
    path = destination / target
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(DatasetError, match="checksum"):
        load_release(tmp_path, relative, world.release["manifest_sha256"])


def test_checksum_valid_but_malformed_native_json_has_safe_dataset_error(tmp_path, native_world):
    import shutil

    world = native_world
    relative = world.release["artifact_ref"]
    destination = (tmp_path / relative).parent
    shutil.copytree((world.root / relative).parent, destination)
    native = b'{"not_a_supported_xgboost_model":true}'
    (destination / "model.json").write_bytes(native)
    manifest_path = destination / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["model_sha256"] = hashlib.sha256(native).hexdigest()
    payload = canonical_json(manifest)
    manifest_path.write_bytes(payload)
    with pytest.raises(DatasetError, match="could not be safely parsed"):
        load_release(tmp_path, relative, hashlib.sha256(payload).hexdigest())


@pytest.mark.parametrize("change", ["foreign_store", "horizon", "features", "model_path", "source_path", "encoder", "dependency"])
def test_manifest_semantics_verified_even_if_content_hash_is_recomputed(tmp_path, native_world, change):
    import shutil

    world = native_world
    relative = world.release["artifact_ref"]
    destination = (tmp_path / relative).parent
    shutil.copytree((world.root / relative).parent, destination)
    path = destination / "manifest.json"
    manifest = json.loads(path.read_bytes())
    if change == "foreign_store":
        manifest["store_id"] = 123
    elif change == "horizon":
        manifest["horizon"] = 30
    elif change == "features":
        manifest["features"] = list(reversed(FEATURE_NAMES))
    elif change == "model_path":
        manifest["model_ref"] = "stores/999/42/model.json"
    elif change == "source_path":
        manifest["source_ref"] = "../source.json"
    elif change == "encoder":
        manifest["encoders"]["series_id"].pop("product:2")
    else:
        manifest["dependency_versions"]["python"] = "unsupported"
    payload = canonical_json(manifest)
    path.write_bytes(payload)
    with pytest.raises(DatasetError):
        load_release(tmp_path, relative, hashlib.sha256(payload).hexdigest())


def test_source_artifact_tampering_refuses_publication_without_any_release(tmp_path, native_world):
    world = copy.copy(native_world)
    world.source = copy.deepcopy(world.source)
    world.source["manifest_sha256"] = "0" * 64
    with pytest.raises(DatasetError, match="manifest checksum"):
        publish(world, release_id="tampered-source")
    assert not (world.root / "releases/stores/999/tampered-source").exists()


def test_concurrent_publication_cannot_replace_an_immutable_native_release(native_world):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    world = native_world
    ready = Barrier(2)

    def attempt():
        ready.wait(timeout=10)
        try:
            return publish(world, release_id="concurrent-once")
        except DatasetError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: attempt(), range(2)))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    model, loaded = load_release(world.root, winners[0]["artifact_ref"], winners[0]["manifest_sha256"])
    assert model is not None and loaded["release_id"] == "concurrent-once"


def test_failed_refit_removes_only_its_own_unpublished_temporary_directory(native_world, monkeypatch):
    world = native_world

    def fail(*args, **kwargs):
        raise DatasetError("Synthetic native refit failure")

    monkeypatch.setattr("app.ml.serving._refit", fail)
    with pytest.raises(DatasetError, match="Synthetic native"):
        publish(world, release_id="failed-refit")
    namespace = world.root / "releases/stores/999"
    assert not (namespace / "failed-refit").exists()
    assert not list(namespace.glob(".failed-refit*"))
    assert (world.root / world.release["artifact_ref"]).is_file()


def test_changed_source_fingerprint_or_future_actual_never_silently_enters_inference(native_world):
    world = native_world
    model, manifest = load_release(world.root, world.release["artifact_ref"], world.release["manifest_sha256"])
    changed = copy.deepcopy(world.dataset)
    changed.fingerprint = "f" * 64
    with pytest.raises(DatasetError, match="source changed"):
        forecast_release(changed, model, manifest)
    changed = copy.deepcopy(world.dataset)
    row = changed.observations.iloc[-1].copy()
    row["date"], row["target"] = world.cutoff + timedelta(days=1), 1e9
    changed.observations = pd.concat([changed.observations, row.to_frame().T], ignore_index=True)
    with pytest.raises(DatasetError, match="cutoff"):
        forecast_release(changed, model, manifest)
    changed = copy.deepcopy(world.dataset)
    changed.observations.loc[0, "target"] += 1
    with pytest.raises(DatasetError, match="source snapshot"):
        forecast_release(changed, model, manifest)


def test_missing_verified_native_or_baseline_substitution_rejected(native_world):
    world = native_world
    with pytest.raises(DatasetError, match="no verified native"):
        forecast_release(world.dataset, None, world.release)


def test_public_model_metadata_cannot_be_promoted(native_world):
    world = native_world
    source = copy.deepcopy(world.source)
    source.update(dataset_type="favorita", store_id=None, namespace="favorita", artifact_ref="favorita/7/manifest.json")
    with pytest.raises(DatasetError, match="store/run"):
        publish(world, source_manifest=source, release_id="forbidden-public")
    with pytest.raises(DatasetError, match="current-store lineage"):
        review_evaluation(world.evaluation, source, world.dataset, review_acknowledged=True)


def coverage(values, batches, *, safety="0.000", step="0.001"):
    from app.services.serving import coverage_projection

    start = date(2026, 11, 2)
    return coverage_projection({start + timedelta(days=index): Decimal(value) for index, value in enumerate(values)},
                               batches, start_date=start, days=len(values), safety_stock=Decimal(safety), unit_step=Decimal(step))


def test_coverage_expiry_day_is_sellable_then_residual_expires_before_next_day():
    result = coverage(["1.000", "1.000"], [{"id": 1, "expiry": date(2026, 11, 2), "quantity": Decimal("2.000")}])
    assert result["forecast_quantity"] == "2.000"
    assert result["projected_expiry_loss"] == "1.000"
    assert result["coverage_gap"] == "1.000"
    assert result["daily"][0]["uncovered_quantity"] == "0.000"
    assert result["daily"][1]["expiry_loss"] == "1.000"


def test_coverage_fefo_consumes_soonest_expiry_without_double_subtraction():
    batches = [{"id": 2, "expiry": None, "quantity": Decimal("2.000")},
               {"id": 1, "expiry": date(2026, 11, 3), "quantity": Decimal("3.000")}]
    before = copy.deepcopy(batches)
    result = coverage(["2.000", "2.000", "2.000"], batches)
    assert result["forecast_quantity"] == "6.000"
    assert result["projected_expiry_loss"] == "0.000"
    assert result["coverage_gap"] == "1.000"
    assert result["suggested_quantity"] == "1.000"
    assert [day["remaining_sellable"] for day in result["daily"]] == ["3.000", "1.000", "0.000"]
    assert batches == before


def test_coverage_large_physical_balance_expiring_cannot_cover_later_days():
    result = coverage(["1.000", "1.000", "1.000"], [{"id": 1, "expiry": date(2026, 11, 2), "quantity": Decimal("10.000")}])
    assert result["projected_expiry_loss"] == "9.000"
    assert result["coverage_gap"] == "2.000"
    assert result["suggested_quantity"] == "2.000"


@pytest.mark.parametrize("initial,expected", [("5.000", "0.000"), ("2.000", "3.000"), ("0.000", "5.000")])
def test_coverage_safety_applies_once_to_window_end_not_each_day(initial, expected):
    result = coverage(["1.000", "1.000", "1.000"], [{"id": 1, "expiry": None, "quantity": Decimal(initial)}], safety="2.000")
    assert result["coverage_gap"] == expected


def test_coverage_fractional_units_use_explicit_increment_and_decimal_ceiling():
    result = coverage(["0.333", "0.222"], [{"id": 1, "expiry": None, "quantity": Decimal("0.125")}], safety="0.100", step="0.250")
    assert result["forecast_quantity"] == "0.555"
    assert result["coverage_gap"] == "0.530"
    assert result["suggested_quantity"] == "0.750"


def test_coverage_initialized_zero_and_zero_forecasts_are_distinct_meaningful_numbers():
    result = coverage(["1.125", "2.250"], [], step="0.125")
    assert result["coverage_gap"] == "3.375"
    assert result["suggested_quantity"] == "3.375"
    zero = coverage(["0.000", "0.000"], [])
    assert zero["suggested_quantity"] == "0.000"


def test_coverage_already_expired_balance_never_meets_a_future_prediction():
    result = coverage(["2.000"], [{"id": 1, "expiry": date(2026, 11, 1), "quantity": Decimal("20.000")}])
    assert result["projected_expiry_loss"] == "20.000"
    assert result["coverage_gap"] == "2.000"


def test_coverage_decimal_overflow_refused():
    from app.services.ml import MLInvalid

    with pytest.raises(MLInvalid, match="precision"):
        coverage(["99999999999.999", "99999999999.999"], [])
