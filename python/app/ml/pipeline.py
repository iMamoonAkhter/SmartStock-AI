"""Reproducible chronological experiments, native artifacts and honest metrics."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app.ml.data import (
    PIPELINE_VERSION,
    Dataset,
    DatasetError,
    canonical_json,
    checksum,
    dataset_manifest,
    describe,
    load_dataset,
    paths,
)
from app.ml.features import (
    BASELINES,
    FEATURE_NAMES,
    fit_encoders,
    recursive_forecast,
    training_matrix,
)

DEVELOPMENT_CONFIG = {"preset": "development", "horizon": 7, "n_estimators": 60,
                      "max_depth": 3, "n_jobs": 1, "seed": 42}


def validated_config(config=None) -> dict:
    result = DEVELOPMENT_CONFIG | (config or {})
    if set(result) != set(DEVELOPMENT_CONFIG) or result != DEVELOPMENT_CONFIG:
        raise DatasetError("Only the bounded seven-day development preset is supported.")
    return result


def metrics(actual, predicted) -> dict:
    actual = np.asarray(actual, dtype=np.float64)
    predicted = np.asarray(predicted, dtype=np.float64)
    if actual.shape != predicted.shape or actual.ndim != 1 or not len(actual):
        raise DatasetError("Metrics require nonempty matching one-dimensional observations.")
    if not np.isfinite(actual).all() or not np.isfinite(predicted).all() or (actual < 0).any():
        raise DatasetError("Metric values must be finite and actual sales nonnegative.")
    error = predicted - actual
    denominator = float(np.abs(actual).sum())
    return {"mae": float(np.abs(error).mean()), "rmse": float(np.sqrt(np.square(error).mean())),
            "wape": float(100 * np.abs(error).sum() / denominator) if denominator else None,
            "bias": float(error.mean()), "bias_definition": "mean(predicted - actual), sales units",
            "observations": len(actual)}


def chronological_splits(dataset: Dataset) -> dict:
    frame = dataset.observations
    if not dataset.eligibility["can_train"]:
        raise DatasetError(dataset.eligibility["reason"])
    end = max(frame.date)
    origins = [end - timedelta(days=21), end - timedelta(days=14), end - timedelta(days=7)]
    series = set(frame.series_id)
    coverage = []
    for index, origin in enumerate(origins):
        past = frame.loc[frame.date <= origin]
        if set(past.series_id) != series or min(past.groupby("series_id").size()) < 7:
            raise DatasetError("Common calendar origins do not leave seven observed past days for every series.")
        future = frame.loc[(frame.date > origin) & (frame.date <= origin + timedelta(days=7))]
        if set(future.series_id) != series:
            raise DatasetError("Each series needs at least one observed label at every common seven-day origin.")
        coverage.append({"split": "validation" if index < 2 else "test", "origin": origin.isoformat(),
                         "train_from": min(past.date).isoformat(), "train_through": origin.isoformat(),
                         "forecast_from": (origin + timedelta(days=1)).isoformat(),
                         "forecast_through": (origin + timedelta(days=7)).isoformat(),
                         "observed_labels": len(future), "possible_labels": len(series) * 7,
                         "coverage": len(future) / (len(series) * 7)})
    return {"horizon": 7, "method": "expanding window, fixed-origin recursive calendar forecasts",
            "validation_origins": [item["origin"] for item in coverage[:2]], "test_origin": coverage[2]["origin"],
            "origin_count": 3, "embargo_days": 0,
            "embargo_reason": "Targets and features are restricted to date <= origin; each forecast uses only recursive predictions.",
            "missing_labels": "Mask unknown future calendar dates equally for all candidates; never fill zeros.",
            "origins": coverage}


def select_candidate(validation_metrics: dict) -> dict:
    # No final-test argument is accepted here: selection cannot peek at holdout.
    order = [*BASELINES, "xgboost"]
    candidate = min(validation_metrics, key=lambda name: (validation_metrics[name]["mae"], order.index(name)))
    return {"candidate": candidate, "validation_metric": "MAE", "reason":
            "Lowest pooled MAE across two chronological validation origins; ties prefer the earlier simpler baseline. Final test was untouched during selection."}


def _fit_model(frame, origin, config):
    from xgboost import XGBRegressor

    encoders = fit_encoders(frame, origin)
    x, y, counts = training_matrix(frame, origin, encoders)
    if len(y) < 14 or min(counts.values(), default=0) < 14:
        raise DatasetError("XGBoost needs at least 14 complete past-only feature rows per series at every origin.")
    model = XGBRegressor(n_estimators=config["n_estimators"], max_depth=config["max_depth"],
                         n_jobs=config["n_jobs"], random_state=config["seed"], learning_rate=0.08,
                         objective="reg:squarederror", tree_method="hist", device="cpu", subsample=1.0,
                         colsample_bytree=1.0, max_bin=128, verbosity=0)
    model.fit(x, y)
    return model, encoders, len(y)


def _origin_predictions(dataset, origin, candidates, model=None, encoders=None):
    predictions = {candidate: recursive_forecast(dataset.observations, origin, candidate=candidate,
                                                model=model, encoders=encoders) for candidate in candidates}
    labels = dataset.observations.loc[(dataset.observations.date > origin) &
                                      (dataset.observations.date <= origin + timedelta(days=7))]
    result = []
    for row in labels.itertuples():
        result.append({"origin": origin.isoformat(), "date": row.date.isoformat(), "series_id": row.series_id,
                       "actual": float(row.target), "predictions": {candidate: predictions[candidate][row.series_id][row.date]
                                                                   for candidate in candidates}})
    return result


def _summarize(rows, candidates):
    overall = {candidate: metrics([row["actual"] for row in rows], [row["predictions"][candidate] for row in rows])
               for candidate in candidates}
    per_series = {series: {candidate: metrics([row["actual"] for row in rows if row["series_id"] == series],
                                             [row["predictions"][candidate] for row in rows if row["series_id"] == series])
                           for candidate in candidates} for series in sorted({row["series_id"] for row in rows})}
    return overall, per_series


def _versions():
    import platform

    import pandas
    import sklearn
    import xgboost
    return {"python": platform.python_version(), "numpy": np.__version__, "pandas": pandas.__version__,
            "scikit_learn": sklearn.__version__, "xgboost": xgboost.__version__}


def reject_linked_artifact_path(path):
    """Reviewed-origin files must use real owned paths, including every parent."""
    path = Path(path).absolute()
    if any(part.is_symlink() or part.is_junction() for part in (path, *path.parents)):
        raise DatasetError("Reviewed model artifacts cannot use symbolic links or directory junctions.")


def save_artifact(*, dataset, store_id, run_id, config, model, encoders, result, settings=None):
    run_text = str(run_id)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_text):
        raise DatasetError("A generated safe training-run identifier is required.")
    if not isinstance(store_id, int) or isinstance(store_id, bool) or store_id <= 0:
        raise DatasetError("A server-verified current store is required for artifact ownership.")
    artifact_root = paths(settings)[2].resolve()
    namespace = "favorita" if dataset.dataset_type == "favorita" else f"stores/{store_id}"
    relative = Path(namespace) / run_text
    target = artifact_root / relative
    if dataset.dataset_type == "reviewed_sales":
        reject_linked_artifact_path(paths(settings)[2])
        reject_linked_artifact_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if artifact_root not in target.parent.resolve().parents:
        raise DatasetError("The artifact namespace resolves outside its configured root.")
    if target.exists():
        raise DatasetError("This training run already has an immutable artifact directory.")
    temporary = Path(tempfile.mkdtemp(prefix=f".{run_text}-", dir=target.parent))
    try:
        model_sha, model_ref = None, None
        if model is not None:
            model.save_model(temporary / "model.json")
            model_sha = checksum(temporary / "model.json")
            model_ref = (relative / "model.json").as_posix()
        manifest = {"schema_version": 1, "pipeline_version": PIPELINE_VERSION, "dataset_type": dataset.dataset_type,
                    "fingerprint": dataset.fingerprint, "namespace": namespace, "run_id": run_text,
                    "store_id": store_id if dataset.dataset_type in {"store_history", "reviewed_sales"} else None,
                    "label": dataset.manifest["label"], "format": "xgboost-json" if model is not None else "baseline-json",
                    "dataset_provenance": dataset.manifest, "eligibility": dataset.eligibility,
                    "model_ref": model_ref, "model_sha256": model_sha, "features": FEATURE_NAMES,
                    "encoders": encoders, "hyperparameters": config, "dependency_versions": _versions(),
                    "selection": result["selection"], "metrics": result["metrics"], "splits": result["splits"],
                    "activation_state": "EXPERIMENTAL_NOT_ACTIVATED", "prediction_clipping": "max(0, prediction) before metrics",
                    "runtime_seconds": result["runtime_seconds"]}
        manifest_bytes = canonical_json(manifest)
        if len(manifest_bytes) > 256 * 1024:
            raise DatasetError("The controlled artifact manifest exceeds its metadata bound.")
        with (temporary / "manifest.json").open("xb") as target_file:
            target_file.write(manifest_bytes)
            target_file.flush()
            os.fsync(target_file.fileno())
        os.rename(temporary, target)  # Same-filesystem atomic directory publication; no overwrite.
        return manifest | {"artifact_ref": (relative / "manifest.json").as_posix(),
                           "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest()}
    finally:
        # This is only the mkdtemp path generated by this invocation, never a user namespace.
        if temporary.exists() and temporary.resolve().parent == target.parent.resolve() and temporary.name.startswith(f".{run_text}-"):
            shutil.rmtree(temporary)


def load_native_artifact(artifact_root: Path, artifact_ref: str, manifest_sha256: str):
    """Server-generated references only; no pickle, arbitrary code or absolute paths."""
    relative = Path(artifact_ref)
    root = artifact_root.resolve()
    if relative.is_absolute() or ".." in relative.parts or not re.fullmatch(r"(?:favorita|stores/[1-9][0-9]*)/[A-Za-z0-9_-]{1,64}/manifest\.json", relative.as_posix()):
        raise DatasetError("Invalid model artifact reference.")
    manifest_path = root / relative
    if root not in manifest_path.resolve().parents or not manifest_path.is_file() or manifest_path.stat().st_size > 256 * 1024:
        raise DatasetError("The model artifact is unavailable.")
    if checksum(manifest_path) != manifest_sha256:
        raise DatasetError("The model manifest checksum does not match.")
    try:
        manifest = json.loads(manifest_path.read_bytes())
    except (OSError, ValueError) as error:
        raise DatasetError("The model manifest is invalid.") from error
    if manifest.get("schema_version") != 1 or manifest.get("pipeline_version") != PIPELINE_VERSION or manifest.get("features") != FEATURE_NAMES:
        raise DatasetError("The model manifest schema is incompatible.")
    model_ref = manifest.get("model_ref")
    if model_ref is None and manifest.get("format") == "baseline-json":
        return None, manifest
    if manifest.get("format") != "xgboost-json" or model_ref != (relative.parent / "model.json").as_posix():
        raise DatasetError("Only a native model in the same owned artifact directory is allowed.")
    model_path = root / model_ref
    if root not in model_path.resolve().parents or not model_path.is_file() or model_path.stat().st_size > 32 * 1024 * 1024 or checksum(model_path) != manifest.get("model_sha256"):
        raise DatasetError("The native model checksum does not match.")
    from xgboost import XGBRegressor
    model = XGBRegressor()
    model.load_model(model_path)
    if model.n_features_in_ != len(FEATURE_NAMES):
        raise DatasetError("The native model feature count is incompatible.")
    return model, manifest


def run_experiment(dataset: Dataset, config=None, progress=None) -> tuple[dict, object, dict]:
    started = time.perf_counter()
    config = validated_config(config)
    progress = progress or (lambda stage: None)
    progress("PREPROCESSING")
    splits = chronological_splits(dataset)
    origins = [date.fromisoformat(item["origin"]) for item in splits["origins"]]
    use_xgb = dataset.eligibility["status"] == "XGBOOST_ELIGIBLE"
    if use_xgb:
        _, _, fit_counts = training_matrix(dataset.observations, origins[0], fit_encoders(dataset.observations, origins[0]))
        use_xgb = min(fit_counts.values(), default=0) >= 14
    candidates = [*BASELINES, *(["xgboost"] if use_xgb else [])]
    warnings = list(dataset.quality["warnings"])
    if not use_xgb:
        warnings.append("BASELINE ONLY: insufficient per-series history or complete 28-day feature windows for XGBoost.")
    if any(item["coverage"] < 1 for item in splits["origins"]):
        warnings.append("Some future labels are unknown; all candidates use the same explicitly observed-label mask.")
    progress("TRAINING")
    validation_rows, fit_rows = [], []
    for origin in origins[:2]:
        progress("TRAINING")
        model, encoders, count = _fit_model(dataset.observations, origin, config) if use_xgb else (None, {}, 0)
        progress("TRAINING")
        fit_rows.append({"origin": origin.isoformat(), "training_feature_rows": count})
        validation_rows.extend(_origin_predictions(dataset, origin, candidates, model, encoders))
    validation_metrics, validation_series = _summarize(validation_rows, candidates)
    selection = select_candidate(validation_metrics)  # Frozen before any final-holdout scoring.
    progress("EVALUATING")
    model, encoders, count = _fit_model(dataset.observations, origins[2], config) if use_xgb else (None, {}, 0)
    progress("EVALUATING")
    fit_rows.append({"origin": origins[2].isoformat(), "training_feature_rows": count})
    test_rows = _origin_predictions(dataset, origins[2], candidates, model, encoders)
    test_metrics, test_series = _summarize(test_rows, candidates)
    comparisons = [dict(row, split="validation") for row in validation_rows] + [dict(row, split="test") for row in test_rows]
    if len(comparisons) > 5000:
        raise DatasetError("Evaluation comparisons exceed the bounded development metadata limit.")
    result = {"dataset": describe(dataset), "quality": dataset.quality, "splits": splits | {"fit_rows": fit_rows},
              "metrics": {"validation": validation_metrics, "test": test_metrics,
                          "per_series": {"validation": validation_series, "test": test_series}},
              "candidates": [{"name": name, "hyperparameters": config if name == "xgboost" else {"horizon": 7}} for name in candidates],
              "selection": selection, "comparisons": comparisons, "warnings": warnings,
              "runtime_seconds": time.perf_counter() - started,
              "resource_limits": {"cpu_only": True, "xgboost_threads": 1, "estimators": 60, "max_series": 100,
                                  "max_store_source_rows": 100000, "max_comparisons": 5000}}
    # Assert strict JSON before either database persistence or artifact publication.
    canonical_json(result)
    return result, model, encoders


def run_pipeline(dataset_type, store_id, config=None, fingerprint=None, run_id=None, progress=None, session=None, settings=None,
                 *, reviewed_dataset_id=None, publication_guard=None):
    started = time.perf_counter()
    progress = progress or (lambda stage: None)
    validated_config(config)
    progress("VALIDATING")
    if dataset_type == "reviewed_sales":
        if reviewed_dataset_id is None or not callable(publication_guard):
            raise DatasetError("Reviewed training requires a pinned approved dataset and a server-owned publication fence.")
        dataset = load_dataset(dataset_type, store_id, session=session, settings=settings, reviewed_dataset_id=reviewed_dataset_id)
    else:
        dataset = load_dataset(dataset_type, store_id, session=session, settings=settings)
    if fingerprint is not None and fingerprint != dataset.fingerprint:
        raise DatasetError("The dataset changed after this training request was created; review eligibility and submit a new request.")
    result, model, encoders = run_experiment(dataset, config=config, progress=progress)
    # Recheck the immutable lineage immediately before publication. DB sessions
    # must use a fresh transaction for this second extraction (worker owns it).
    if dataset_type == "favorita":
        current = dataset_manifest(dataset_type, store_id, settings=settings)
        if current.get("fingerprint") != dataset.fingerprint:
            raise DatasetError("The dataset changed during training; no artifact was published.")
    progress("SAVING")
    result["runtime_seconds"] = time.perf_counter() - started
    with publication_guard() if dataset_type == "reviewed_sales" else nullcontext():
        result["artifact_manifest"] = save_artifact(dataset=dataset, store_id=store_id, run_id=run_id, config=validated_config(config),
                                                     model=model, encoders=encoders, result=result, settings=settings)
    return result
