"""Reviewed, immutable store releases and bounded seven-day inference.

This module is deliberately SQL-free. The orchestration service supplies a
verified store, complete-day attestation and freshly extracted source lineage.
Phase 6 evaluation artifacts/results are read and never changed or re-scored.
"""

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np

from app.ml.data import (
    PIPELINE_VERSION,
    Dataset,
    DatasetError,
    _dates,
    audit_observations,
    canonical_json,
    paths,
)
from app.ml.features import (
    BASELINES,
    FEATURE_NAMES,
    fit_encoders,
    recursive_forecast,
    training_matrix,
)
from app.ml.pipeline import (
    _versions,
    load_native_artifact,
    metrics,
    select_candidate,
    validated_config,
)

SERVING_VERSION = "phase7-store-serving-v1"
MAX_QUANTITY = Decimal("99999999999.999")
QUANTITY_STEP = Decimal("0.001")
IDENTITY_COLUMNS = ("series_id", "entity", "group")
RELEASE_REFERENCE = r"releases/stores/([1-9][0-9]*)/([A-Za-z0-9][A-Za-z0-9_-]{0,63})/manifest\.json"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_MODEL_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class ReleasePolicy:
    """Predeclared QA thresholds, not an optimization over final-test results."""

    max_source_age_days: int = 1
    max_wape: float = 50.0
    max_abs_bias_ratio: float = 0.25
    min_history_days: int = 30

    def __post_init__(self):
        if (isinstance(self.max_source_age_days, bool) or not isinstance(self.max_source_age_days, int)
                or not 1 <= self.max_source_age_days <= 7
                or isinstance(self.min_history_days, bool) or not isinstance(self.min_history_days, int)
                or not 30 <= self.min_history_days <= 365):
            raise DatasetError("The release history/freshness policy is invalid.")
        for value, upper in ((self.max_wape, 200.0), (self.max_abs_bias_ratio, 2.0)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= upper:
                raise DatasetError("The release accuracy policy is invalid.")


def _store_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DatasetError("A server-verified current store is required.")
    return value


def _date(value, label):
    # datetime is deliberately rejected: store-local date semantics are explicit.
    if type(value) is not date:
        raise DatasetError(f"A declared store-local {label} date is required.")
    if value.year < 1000:
        raise DatasetError("Release dates must fit the MySQL supported calendar.")
    return value


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def numerical_json_equal(left, right):
    """Allow only tiny finite JSON-double roundtrip differences, never structure.

    MySQL JSON can render the same binary double with a nearby decimal spelling.
    Immutable artifact metrics still own model selection and quality decisions;
    this matcher only verifies the persisted numerical copy against that source.
    """
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) or isinstance(right, dict):
        return (isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys()
                and all(numerical_json_equal(left[key], right[key]) for key in left))
    if isinstance(left, list) or isinstance(right, list):
        return (isinstance(left, list) and isinstance(right, list) and len(left) == len(right)
                and all(numerical_json_equal(a, b) for a, b in zip(left, right, strict=True)))
    if isinstance(left, (int, float)) or isinstance(right, (int, float)):
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            return False
        if isinstance(left, int) and isinstance(right, int):
            return left == right
        return (math.isfinite(left) and math.isfinite(right)
                and math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-12))
    return type(left) is type(right) and left == right


def _frame(dataset):
    if not isinstance(dataset, Dataset) or dataset.dataset_type != "store_history":
        raise DatasetError("Only authenticated store historical sales can produce an operational release.")
    if not _digest(dataset.fingerprint):
        raise DatasetError("The store source fingerprint is invalid.")
    frame = _dates(dataset.observations)
    if frame.empty or len(frame) > 100_000:
        raise DatasetError("Store history is empty or exceeds the bounded serving resource limit.")
    return frame


def validate_release_dataset(dataset, *, store_id, cutoff, as_of_date, product_ids=None, policy=None):
    """Reject unknown days and identities; never interpret absent dates as zeros."""
    policy = policy or ReleasePolicy()
    _store_id(store_id)
    _date(cutoff, "last fully observed sales")
    _date(as_of_date, "as-of")
    frame = _frame(dataset)
    if dataset.manifest.get("store_id") != store_id:
        raise DatasetError("The dataset does not belong to the current store.")
    age = (as_of_date - cutoff).days
    if age < 1:
        raise DatasetError("The last fully observed sales date must precede the store-local as-of day; partial-day labels cannot be served.")
    if age > policy.max_source_age_days:
        raise DatasetError("The sales export is stale under the configured complete-day freshness policy.")
    if cutoff > date.max - timedelta(days=7) or cutoff < date.min + timedelta(days=365):
        raise DatasetError("The cutoff cannot support a bounded seven-day forecast calendar.")
    if max(frame.date) != cutoff:
        raise DatasetError("History must end exactly at the declared fully observed cutoff; later or missing cutoff labels require review.")
    observed_ids, series = set(), []
    for key, group in frame.groupby("series_id", sort=True):
        match = re.fullmatch(r"product:([1-9][0-9]*)", key)
        if match is None:
            raise DatasetError("A store release requires genuine current-store product identities, not public families.")
        product_id = int(match[1])
        if set(group.entity) != {str(product_id)} or set(group["group"]) != {"category-not-used-without-asof-history"}:
            raise DatasetError("A product series has incompatible Phase 6 store feature identities.")
        first, last = min(group.date), max(group.date)
        if last != cutoff or (last - first).days + 1 != len(group):
            raise DatasetError("Every product needs contiguous observed daily history through cutoff; unknown days are never filled with zero.")
        if len(group) < policy.min_history_days:
            raise DatasetError("A product has insufficient complete observed history under the release policy.")
        if any(Decimal(str(value)) > MAX_QUANTITY for value in group.target):
            raise DatasetError("An observed daily quantity exceeds the serving Decimal bound.")
        observed_ids.add(product_id)
        series.append({"series_id": key, "product_id": product_id, "observations": len(group),
                       "first_date": first.isoformat(), "last_date": last.isoformat(), "missing_days": 0})
    if product_ids is not None:
        supplied = list(product_ids)
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in supplied):
            raise DatasetError("The current-store catalog identities are invalid.")
        if set(supplied) != observed_ids:
            raise DatasetError("The current active catalog and evaluated product history differ; missing or ineligible products cannot silently disappear.")
    quality = audit_observations(frame)
    return {"passed": True, "policy": asdict(policy), "store_id": store_id, "cutoff": cutoff.isoformat(),
            "as_of_date": as_of_date.isoformat(), "source_age_days": age,
            "forecast_from": (cutoff + timedelta(days=1)).isoformat(),
            "forecast_through": (cutoff + timedelta(days=7)).isoformat(),
            "observations": len(frame), "series_count": len(series), "per_product": series,
            "missing_days": quality["missing_days"], "complete_day_attestation_required": True}


def _encoders(encoders, frame):
    if not isinstance(encoders, dict) or set(encoders) != set(IDENTITY_COLUMNS):
        raise DatasetError("The release needs the exact three frozen Phase 6 encoders.")
    for column in IDENTITY_COLUMNS:
        values = encoders[column]
        if (not isinstance(values, dict) or set(values) != set(frame[column])
                or any(isinstance(code, bool) or not isinstance(code, int) for code in values.values())
                or values != {value: code for code, value in enumerate(sorted(frame[column].unique()))}):
            raise DatasetError("Unknown, missing or remapped series codes are incompatible with the frozen release encoders.")


def _metric_gate(score, actual, *, policy, label):
    required = ("mae", "rmse", "bias", "observations")
    if not isinstance(score, dict) or any(key not in score for key in required):
        raise DatasetError("Complete per-product accuracy evidence is required before release.")
    for name in required[:3]:
        value = score[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise DatasetError("Release accuracy evidence must be finite.")
    mean_actual = float(np.mean(actual))
    wape = score.get("wape")
    if mean_actual == 0:
        if wape is not None or score["mae"] != 0 or score["bias"] != 0:
            raise DatasetError(f"{label} fails the zero-observed-sales accuracy gate.")
        ratio = 0.0
    else:
        if (isinstance(wape, bool) or not isinstance(wape, (int, float))
                or not math.isfinite(wape) or wape < 0 or wape > policy.max_wape):
            raise DatasetError(f"{label} fails the predeclared WAPE quality gate.")
        ratio = abs(float(score["bias"])) / mean_actual
        if ratio > policy.max_abs_bias_ratio:
            raise DatasetError(f"{label} fails the predeclared signed-bias quality gate.")
    return ratio


def review_evaluation(result, source_manifest, dataset, *, policy=None, review_acknowledged=False):
    """Verify validation-frozen selection and fixed QA, without re-running a test."""
    policy = policy or ReleasePolicy()
    if review_acknowledged is not True:
        raise DatasetError("An administrator must explicitly review accuracy, bias and observed-sales/stockout limitations.")
    frame = _frame(dataset)
    if (not isinstance(source_manifest, dict) or source_manifest.get("schema_version") != 1
            or source_manifest.get("pipeline_version") != PIPELINE_VERSION
            or source_manifest.get("dataset_type") != "store_history"
            or source_manifest.get("store_id") != dataset.manifest.get("store_id")
            or source_manifest.get("fingerprint") != dataset.fingerprint
            or source_manifest.get("features") != FEATURE_NAMES
            or source_manifest.get("activation_state") != "EXPERIMENTAL_NOT_ACTIVATED"):
        raise DatasetError("The evaluated source manifest does not match current-store lineage or the exact feature schema.")
    if not isinstance(result, dict):
        raise DatasetError("A completed seven-day evaluation is required.")
    described = result.get("dataset", {})
    if (described.get("dataset_type") != "store_history" or described.get("fingerprint") != dataset.fingerprint
            or described.get("provenance", {}).get("store_id") != dataset.manifest.get("store_id")):
        raise DatasetError("The completed evaluation belongs to a different store or source snapshot.")
    try:
        # Artifact bytes, not a database's rounded numerical copy, remain the
        # authoritative frozen basis for selection and fixed quality gates.
        scores, splits = source_manifest["metrics"], result["splits"]
        config = validated_config(source_manifest["hyperparameters"])
        if source_manifest["dependency_versions"] != _versions():
            raise DatasetError("The evaluated dependency versions differ from this serving runtime; reevaluate before release.")
        if (not numerical_json_equal(scores, result["metrics"]) or source_manifest["splits"] != splits
                or splits["horizon"] != 7 or splits["origin_count"] != 3):
            raise DatasetError("The immutable evaluation metadata is inconsistent or does not cover seven days.")
        selected = select_candidate(scores["validation"])["candidate"]
        if (source_manifest["selection"] != result["selection"] or selected != result["selection"]["candidate"]
                or selected not in (*BASELINES, "xgboost")):
            raise DatasetError("The release candidate must remain the validation-selected winner, independently of test scores.")
        names = list(scores["validation"])
        if set(names) not in (set(BASELINES), {*BASELINES, "xgboost"}) or set(scores["test"]) != set(names):
            raise DatasetError("The evaluation must retain all three baseline comparisons.")
        rows = result["comparisons"]
        if not isinstance(rows, list) or not rows or len(rows) > 5000:
            raise DatasetError("The evaluated comparison evidence is missing or exceeds its bound.")
        expected_series = set(frame.series_id)
        origin_records = splits["origins"]
        if (len(origin_records) != 3 or [row["split"] for row in origin_records] != ["validation", "validation", "test"]
                or splits["validation_origins"] != [row["origin"] for row in origin_records[:2]]
                or splits["test_origin"] != origin_records[2]["origin"]):
            raise DatasetError("The evaluation needs two validation origins and one untouched later test origin.")
        origins = [date.fromisoformat(row["origin"]) for row in origin_records]
        if origins[1] - origins[0] != timedelta(days=7) or origins[2] - origins[1] != timedelta(days=7):
            raise DatasetError("The evaluated seven-day origins are incompatible.")
        expected = {(split["split"], split["origin"], series, (origin + timedelta(days=step)).isoformat())
                    for split, origin in zip(origin_records, origins, strict=True)
                    for series in expected_series for step in range(1, 8)}
        actual_keys = {(row["split"], row["origin"], row["series_id"], row["date"]) for row in rows}
        if (len(actual_keys) != len(rows) or actual_keys != expected
                or origins[-1] + timedelta(days=7) != max(frame.date)
                or any(row["coverage"] != 1 or row["observed_labels"] != len(expected_series) * 7
                       or row["possible_labels"] != len(expected_series) * 7 for row in origin_records)):
            raise DatasetError("Every evaluated product needs all seven genuine labels at every origin; gaps cannot be hidden by pooled metrics.")
        known = {(row.series_id, row.date.isoformat()): float(row.target) for row in frame.itertuples()}
        for row in rows:
            if (set(row["predictions"]) != set(names)
                    or not numerical_json_equal(float(row["actual"]), known[(row["series_id"], row["date"])])):
                raise DatasetError("Historical comparison labels or candidate identities no longer match the source snapshot.")
            if any(not math.isfinite(float(value)) or float(value) < 0 for value in row["predictions"].values()):
                raise DatasetError("Historical predictions must be finite and nonnegative.")
        per_product = []
        for split in ("validation", "test"):
            subset = [row for row in rows if row["split"] == split]
            for candidate in names:
                calculated = metrics([row["actual"] for row in subset], [row["predictions"][candidate] for row in subset])
                if not numerical_json_equal(calculated, scores[split][candidate]):
                    raise DatasetError("Stored pooled metrics differ from their immutable recorded comparisons.")
            _metric_gate(scores[split][selected], [known[(row["series_id"], row["date"])] for row in subset],
                         policy=policy, label=f"Pooled {split}")
        for series_id in sorted(expected_series):
            item = {"series_id": series_id, "product_id": int(series_id.split(":")[1])}
            for split in ("validation", "test"):
                subset = [row for row in rows if row["split"] == split and row["series_id"] == series_id]
                for candidate in names:
                    calculated = metrics([row["actual"] for row in subset], [row["predictions"][candidate] for row in subset])
                    if not numerical_json_equal(calculated, scores["per_series"][split][series_id][candidate]):
                        raise DatasetError("Stored per-product metrics differ from the recorded comparisons.")
                score = scores["per_series"][split][series_id][selected]
                ratio = _metric_gate(score, [known[(row["series_id"], row["date"])] for row in subset],
                                     policy=policy, label=f"Product {series_id} {split}")
                item[split] = dict(score, absolute_bias_ratio=ratio)
            item["warnings"] = ["Observed sales can understate unconstrained demand during stockouts.",
                                "Seven-day historical errors do not provide calibrated prediction intervals."]
            if item["test"]["bias"] != 0:
                item["warnings"].append("Historical signed bias is nonzero; review the direction and magnitude before replenishment decisions.")
            per_product.append(item)
        if selected == "xgboost" and not source_manifest.get("encoders"):
            raise DatasetError("The selected XGBoost candidate requires its original frozen evaluated encoders.")
        encoders = source_manifest.get("encoders") or fit_encoders(frame, max(frame.date))
        _encoders(encoders, frame)
        if selected == "xgboost" and source_manifest.get("format") != "xgboost-json":
            raise DatasetError("The selected XGBoost candidate lacks a verified native evaluation artifact.")
        canonical_json(result)
    except DatasetError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError) as error:
        raise DatasetError("The completed evaluation has incompatible or incomplete release evidence.") from error
    return {"passed": True, "review_acknowledged": True, "policy": asdict(policy),
            "selected_candidate": selected, "selection_basis": "validation-only pooled MAE; final test never re-selects the candidate",
            "validation_comparison": scores["validation"], "selected_test": scores["test"][selected],
            "per_product": per_product, "configuration": config, "missing_evaluation_labels": 0,
            "warnings": ["Estimates describe observed sales, not latent consumer demand.",
                         "Fixed quality gates are development safeguards, not accuracy guarantees or calibrated uncertainty."]}


def _source_snapshot(dataset, cutoff):
    frame = _frame(dataset)
    if any(frame.date > cutoff):
        raise DatasetError("Source observations after the declared model cutoff cannot enter a release snapshot.")
    return {"schema_version": 1, "store_id": dataset.manifest["store_id"], "fingerprint": dataset.fingerprint,
            "cutoff": cutoff.isoformat(), "observations": [
                {"series_id": row.series_id, "date": row.date.isoformat(), "target": str(float(row.target)),
                 "entity": row.entity, "group": row.group} for row in frame.itertuples()]}


def _safe_path(root, reference, *, pattern=None):
    if not isinstance(reference, str) or (pattern is not None and re.fullmatch(pattern, reference) is None):
        raise DatasetError("Invalid owned release artifact reference.")
    relative = Path(reference)
    if relative.is_absolute() or ".." in relative.parts or "\\" in reference:
        raise DatasetError("Invalid owned release artifact reference.")
    path = root / relative
    if root not in path.resolve().parents:
        raise DatasetError("The release artifact resolves outside its configured namespace.")
    current = path
    while current != root:
        if current.is_symlink():
            raise DatasetError("Release artifacts cannot use symbolic links.")
        current = current.parent
    return path


def _write_json(path, value, *, limit):
    payload = canonical_json(value)
    if len(payload) > limit:
        raise DatasetError("The bounded release artifact exceeds its safe metadata limit.")
    with path.open("xb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())
    return hashlib.sha256(payload).hexdigest()


def _read_verified(path, expected, *, limit):
    if not _digest(expected) or not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise DatasetError("The owned release artifact is missing or exceeds its safe bound.")
    payload = path.read_bytes()
    if len(payload) > limit or hashlib.sha256(payload).hexdigest() != expected:
        raise DatasetError("The release artifact checksum does not match.")
    return payload


def _refit(frame, cutoff, config, encoders):
    """Same bounded Phase 6 XGBoost configuration, with frozen evaluated codes."""
    from xgboost import XGBRegressor

    _encoders(encoders, frame)
    x, y, counts = training_matrix(frame, cutoff, encoders)
    if len(y) < 14 or min(counts.values(), default=0) < 14:
        raise DatasetError("The deployment refit needs fourteen complete 28-day feature rows per product.")
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise DatasetError("Deployment refitting requires genuinely observed contiguous feature windows.")
    model = XGBRegressor(n_estimators=config["n_estimators"], max_depth=config["max_depth"],
                         n_jobs=1, random_state=config["seed"], learning_rate=0.08,
                         objective="reg:squarederror", tree_method="hist", device="cpu", subsample=1.0,
                         colsample_bytree=1.0, max_bin=128, verbosity=0)
    model.fit(x, y)
    return model, len(y), counts


def publish_release(dataset, *, store_id, release_id, source_version_id, source_run_id, source_manifest,
                    evaluation, cutoff, as_of_date, product_ids=None, policy=None,
                    review_acknowledged=False, settings=None):
    """Refit once and atomically publish a separate immutable deployment namespace."""
    policy = policy or ReleasePolicy()
    history_qa = validate_release_dataset(dataset, store_id=store_id, cutoff=cutoff, as_of_date=as_of_date,
                                         product_ids=product_ids, policy=policy)
    for value in (source_version_id, source_run_id):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise DatasetError("A completed evaluated model version and training run are required.")
    release_text = str(release_id)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", release_text):
        raise DatasetError("A server-generated safe release identifier is required.")
    root = paths(settings)[2].resolve()
    expected_source = f"stores/{store_id}/{source_run_id}/manifest.json"
    if (source_manifest.get("artifact_ref") != expected_source or source_manifest.get("run_id") != str(source_run_id)
            or source_manifest.get("namespace") != f"stores/{store_id}"):
        raise DatasetError("The evaluated source artifact does not belong to this store/run.")
    _, actual_manifest = load_native_artifact(root, expected_source, source_manifest.get("manifest_sha256"))
    if actual_manifest != {key: value for key, value in source_manifest.items() if key not in {"artifact_ref", "manifest_sha256"}}:
        raise DatasetError("The reviewed source manifest differs from its verified immutable artifact.")
    qa = review_evaluation(evaluation, source_manifest, dataset, policy=policy, review_acknowledged=review_acknowledged)
    frame = _frame(dataset)
    config = validated_config(source_manifest["hyperparameters"])
    encoders = source_manifest.get("encoders") or fit_encoders(frame, cutoff)
    _encoders(encoders, frame)
    relative = f"releases/stores/{store_id}/{release_text}"
    target = _safe_path(root, f"{relative}/manifest.json", pattern=RELEASE_REFERENCE).parent
    target.parent.mkdir(parents=True, exist_ok=True)
    _safe_path(root, f"{relative}/manifest.json", pattern=RELEASE_REFERENCE)
    reservation = target.parent / f".{release_text}.publishing"
    reserved, temporary = False, None
    try:
        try:
            with reservation.open("xb"):
                reserved = True
        except FileExistsError:
            raise DatasetError("This immutable release is already being published; inspect the original intent.") from None
        if target.exists():
            raise DatasetError("This immutable deployment release already exists and cannot be overwritten.")
        temporary = Path(tempfile.mkdtemp(prefix=f".{release_text}-", dir=target.parent))
        selected = qa["selected_candidate"]
        model, count, counts = _refit(frame, cutoff, config, encoders) if selected == "xgboost" else (None, 0, {})
        source_sha = _write_json(temporary / "source.json", _source_snapshot(dataset, cutoff), limit=MAX_SOURCE_BYTES)
        model_sha = model_ref = None
        if model is not None:
            model_path = temporary / "model.json"
            model.save_model(model_path)
            if model_path.stat().st_size > MAX_MODEL_BYTES:
                raise DatasetError("The bounded native deployment model exceeds its file limit.")
            # Windows requires a writable descriptor for FlushFileBuffers.
            with model_path.open("r+b") as source:
                model_sha = hashlib.sha256(source.read()).hexdigest()
                source.flush()
                os.fsync(source.fileno())
            model_ref = f"{relative}/model.json"
        manifest = {"schema_version": 1, "serving_version": SERVING_VERSION, "pipeline_version": PIPELINE_VERSION,
                    "dataset_type": "store_history", "store_id": store_id, "release_id": release_text,
                    "source_version_id": source_version_id, "source_run_id": source_run_id,
                    "evaluation_artifact_ref": expected_source, "evaluation_manifest_sha256": source_manifest["manifest_sha256"],
                    "source_fingerprint": dataset.fingerprint, "source_ref": f"{relative}/source.json", "source_sha256": source_sha,
                    "source_provenance": dataset.manifest, "format": "xgboost-json" if model is not None else "baseline-json",
                    "model_ref": model_ref, "model_sha256": model_sha, "selected_candidate": selected,
                    "selection": evaluation["selection"], "horizon": 7, "cutoff": cutoff.isoformat(),
                    "last_training_date": cutoff.isoformat(), "as_of_date": as_of_date.isoformat(),
                    "features": FEATURE_NAMES, "encoders": encoders, "hyperparameters": config,
                    "dependency_versions": _versions(), "qa": qa, "history_qa": history_qa,
                    "training_feature_rows": count, "training_feature_rows_by_series": counts,
                    "fit_policy": "New full eligible-history refit through declared cutoff; no historical holdout rescoring.",
                    "baseline_rule": selected if selected in BASELINES else None,
                    "quantity_policy": "Nonnegative clipping, finite Decimal(14,3), half-up rounding at API/persistence boundary.",
                    "activation_state": "REVIEWED_NOT_ACTIVATED"}
        manifest_sha = _write_json(temporary / "manifest.json", manifest, limit=MAX_MANIFEST_BYTES)
        if target.exists():
            raise DatasetError("This immutable deployment release already exists and cannot be overwritten.")
        os.rename(temporary, target)
        return manifest | {"artifact_ref": f"{relative}/manifest.json", "manifest_sha256": manifest_sha}
    finally:
        if (temporary is not None and temporary.exists() and temporary.parent.resolve() == target.parent.resolve()
                and temporary.name.startswith(f".{release_text}-")):
            shutil.rmtree(temporary)
        if reserved:
            reservation.unlink(missing_ok=True)


def _validate_manifest(manifest, *, store_id, release_id):
    if (manifest.get("schema_version") != 1 or manifest.get("serving_version") != SERVING_VERSION
            or manifest.get("pipeline_version") != PIPELINE_VERSION or manifest.get("dataset_type") != "store_history"
            or manifest.get("store_id") != store_id or manifest.get("release_id") != release_id
            or manifest.get("horizon") != 7 or manifest.get("features") != FEATURE_NAMES
            or manifest.get("activation_state") != "REVIEWED_NOT_ACTIVATED"
            or manifest.get("dependency_versions") != _versions() or not _digest(manifest.get("source_fingerprint"))):
        raise DatasetError("The deployment manifest schema, ownership, features or dependency versions are incompatible.")
    validated_config(manifest.get("hyperparameters"))
    if manifest.get("selected_candidate") not in (*BASELINES, "xgboost"):
        raise DatasetError("The deployment selected candidate is unsupported.")
    if (manifest.get("selection", {}).get("candidate") != manifest["selected_candidate"]
            or manifest.get("qa", {}).get("passed") is not True
            or manifest.get("qa", {}).get("selected_candidate") != manifest["selected_candidate"]
            or manifest.get("qa", {}).get("review_acknowledged") is not True):
        raise DatasetError("A deployment requires reviewed validation-selected QA evidence.")


def load_release(artifact_root, artifact_ref, manifest_sha256):
    """Load hashed native JSON only from the exact server-owned release namespace."""
    root = Path(artifact_root).resolve()
    path = _safe_path(root, artifact_ref, pattern=RELEASE_REFERENCE)
    match = re.fullmatch(RELEASE_REFERENCE, artifact_ref)
    try:
        manifest = json.loads(_read_verified(path, manifest_sha256, limit=MAX_MANIFEST_BYTES))
        _validate_manifest(manifest, store_id=int(match[1]), release_id=match[2])
        relative = path.relative_to(root).parent.as_posix()
        if manifest.get("source_ref") != f"{relative}/source.json":
            raise DatasetError("The release source snapshot must remain in its owned immutable directory.")
        source_path = _safe_path(root, manifest["source_ref"])
        snapshot = json.loads(_read_verified(source_path, manifest.get("source_sha256"), limit=MAX_SOURCE_BYTES))
        if (snapshot.get("schema_version") != 1 or snapshot.get("store_id") != manifest["store_id"]
                or snapshot.get("fingerprint") != manifest["source_fingerprint"] or snapshot.get("cutoff") != manifest["cutoff"]):
            raise DatasetError("The release source snapshot lineage is incompatible.")
        import pandas as pd

        frame = _dates(pd.DataFrame(snapshot["observations"]))
        frozen_dataset = Dataset("store_history", frame, manifest["source_provenance"], manifest["source_fingerprint"], {}, {})
        policy = ReleasePolicy(**manifest["history_qa"]["policy"])
        current_qa = validate_release_dataset(frozen_dataset, store_id=manifest["store_id"],
                                            cutoff=date.fromisoformat(manifest["cutoff"]),
                                            as_of_date=date.fromisoformat(manifest["as_of_date"]), policy=policy)
        if current_qa != manifest["history_qa"]:
            raise DatasetError("The release source coverage differs from its reviewed immutable QA.")
        _encoders(manifest["encoders"], frame)
        candidate = manifest["selected_candidate"]
        if candidate in BASELINES:
            if (manifest.get("format") != "baseline-json" or manifest.get("model_ref") is not None
                    or manifest.get("model_sha256") is not None or manifest.get("baseline_rule") != candidate
                    or (path.parent / "model.json").exists()):
                raise DatasetError("A selected baseline release must use genuine source/rule JSON, not a substituted native model.")
            return None, manifest
        if manifest.get("format") != "xgboost-json" or manifest.get("model_ref") != f"{relative}/model.json":
            raise DatasetError("The selected native model must remain in its owned release directory.")
        native = _read_verified(_safe_path(root, manifest["model_ref"]), manifest.get("model_sha256"), limit=MAX_MODEL_BYTES)
        from xgboost import XGBRegressor
        from xgboost.core import XGBoostError

        try:
            model = XGBRegressor(n_jobs=1, device="cpu")
            model.load_model(bytearray(native))
            model.set_params(n_jobs=1, device="cpu")
            if model.n_features_in_ != len(FEATURE_NAMES):
                raise DatasetError("The native deployment feature count is incompatible.")
        except XGBoostError as error:
            raise DatasetError("The native deployment model could not be safely parsed or loaded.") from error
        return model, manifest
    except DatasetError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        raise DatasetError("The deployment artifact could not be safely verified or loaded.") from error


def forecast_release(dataset, model, manifest, *, horizon=7):
    """Exact Phase 6 recursive transformation; return Decimal-safe quantities."""
    if type(horizon) is not int or horizon != 7:
        raise DatasetError("Only separately evaluated seven-day serving is implemented; 14/30 days are unsupported.")
    try:
        _validate_manifest(manifest, store_id=dataset.manifest.get("store_id"), release_id=manifest["release_id"])
        if dataset.fingerprint != manifest["source_fingerprint"]:
            raise DatasetError("The source changed since release; review new history/catalog lineage and retrain rather than silently serving stale data.")
        cutoff = date.fromisoformat(manifest["cutoff"])
        policy = ReleasePolicy(**manifest["history_qa"]["policy"])
        history_qa = validate_release_dataset(dataset, store_id=manifest["store_id"], cutoff=cutoff,
                                              as_of_date=date.fromisoformat(manifest["as_of_date"]), policy=policy)
        if history_qa != manifest["history_qa"]:
            raise DatasetError("The current history no longer matches the reviewed release coverage.")
        if hashlib.sha256(canonical_json(_source_snapshot(dataset, cutoff))).hexdigest() != manifest["source_sha256"]:
            raise DatasetError("The current observed source snapshot differs from the frozen deployment data.")
        frame = _frame(dataset)
        _encoders(manifest["encoders"], frame)
        candidate = manifest["selected_candidate"]
        if candidate == "xgboost" and model is None:
            raise DatasetError("The selected XGBoost release has no verified native model.")
        if candidate in BASELINES and model is not None:
            raise DatasetError("A selected baseline must not be substituted with an XGBoost predictor.")
        predictions = recursive_forecast(frame, cutoff, candidate=candidate, model=model,
                                         encoders=manifest["encoders"], horizon=7)
        points = []
        for series_id, values in predictions.items():
            for day, value in values.items():
                if not math.isfinite(value):
                    raise DatasetError("A model produced a nonfinite forecast.")
                quantity = Decimal(str(max(0.0, value))).quantize(QUANTITY_STEP, rounding=ROUND_HALF_UP)
                if quantity > MAX_QUANTITY:
                    raise DatasetError("A forecast quantity exceeds Decimal(14,3) and requires manual review.")
                points.append({"series_id": series_id, "product_id": int(series_id.split(":")[1]),
                               "date": day.isoformat(), "predicted_quantity": format(quantity, ".3f")})
        return points
    except DatasetError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, ArithmeticError) as error:
        raise DatasetError("The deployment forecast cannot be reproduced safely from its reviewed source.") from error
