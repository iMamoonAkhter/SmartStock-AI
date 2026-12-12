"""Bounded read-only adapters and immutable, source-specific data lineage."""

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd
from sqlalchemy import select

PIPELINE_VERSION = "phase6-origin-v1"
ROOT = Path(__file__).resolve().parents[3]
SOURCE_URL = "https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data"
FAVORITA_SELECTION = {"stores": [1, 2], "families": ["BREAD/BAKERY", "DAIRY"], "calendar_days": 210}
MAX_STORE_ROWS = 100_000
MAX_SERIES = 100
MAX_BENCHMARK_ROWS = 10_000


class DatasetError(ValueError):
    """An intentionally safe data/pipeline error suitable for an API summary."""


@dataclass
class Dataset:
    dataset_type: str
    observations: pd.DataFrame
    manifest: dict
    fingerprint: str
    quality: dict
    eligibility: dict


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def paths(settings=None) -> tuple[Path, Path, Path]:
    archive = Path(getattr(settings, "ml_favorita_path", None) or ROOT.parent / "store-sales-time-series-forecasting.zip")
    staging = Path(getattr(settings, "ml_staging_dir", None) or ROOT / "data/processed/benchmarks/favorita")
    artifacts = Path(getattr(settings, "ml_artifact_dir", None) or ROOT / "python/app/ml/artifacts")
    return archive, staging, artifacts


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".staging-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as target:
            target.write(canonical_json(value))
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _dates(frame: pd.DataFrame) -> pd.DataFrame:
    required = {"series_id", "date", "target", "entity", "group"}
    if not required.issubset(frame.columns):
        raise DatasetError("Dataset columns do not match the observed-sales schema.")
    frame = frame.copy()
    parsed = pd.to_datetime(frame["date"], format="%Y-%m-%d", errors="coerce")
    target = pd.to_numeric(frame["target"], errors="coerce")
    if parsed.isna().any() or target.isna().any() or not np.isfinite(target.to_numpy(dtype=float)).all():
        raise DatasetError("Dataset has malformed dates or nonfinite targets.")
    if (target < 0).any():
        raise DatasetError("Observed sales cannot be negative.")
    frame["date"] = parsed.dt.date
    frame["target"] = target.astype("float64")
    frame["series_id"] = frame["series_id"].astype(str)
    frame["entity"] = frame["entity"].astype(str)
    frame["group"] = frame["group"].astype(str)
    if frame.duplicated(["series_id", "date"]).any():
        raise DatasetError("Dataset has duplicate series/date observations.")
    if frame["series_id"].nunique() > MAX_SERIES:
        raise DatasetError("The development experiment supports at most 100 series.")
    return frame.sort_values(["series_id", "date"]).reset_index(drop=True)


def audit_observations(frame: pd.DataFrame, *, raw_records: int | None = None) -> dict:
    frame = _dates(frame)
    series = []
    for key, group in frame.groupby("series_id", sort=True):
        first, last = group["date"].min(), group["date"].max()
        calendar = (last - first).days + 1
        series.append({"series_id": key, "observations": len(group), "first_date": first.isoformat(),
                       "last_date": last.isoformat(), "calendar_days": calendar,
                       "missing_days": calendar - len(group), "zero_sale_rate": float((group.target == 0).mean()),
                       "intermittent": bool((group.target == 0).mean() >= 0.5)})
    return {"raw_records": len(frame) if raw_records is None else raw_records, "observations": len(frame),
            "series_count": len(series), "first_date": min(frame.date).isoformat() if len(frame) else None,
            "last_date": max(frame.date).isoformat() if len(frame) else None,
            "duplicate_series_dates": 0, "malformed_dates": 0, "negative_targets": 0,
            "missing_days": sum(item["missing_days"] for item in series),
            "zero_sale_rate": float((frame.target == 0).mean()) if len(frame) else None,
            "series": series, "target_dtype": "float64 (fractional quantities retained)",
            "warnings": ["Forecasts describe observed sales, not latent customer demand.",
                         "Unknown days are never filled with zero; closures, missing exports and stockouts are not distinguished.",
                         "Business quantities remain Decimal; ML float64 arithmetic can introduce binary rounding."]}


def eligibility(quality: dict, settings=None) -> dict:
    baseline_days = int(getattr(settings, "ml_baseline_min_days", 30))
    xgboost_days = int(getattr(settings, "ml_xgboost_min_days", 90))
    counts = [item["observations"] for item in quality["series"]]
    minimum = min(counts, default=0)
    status = "UNAVAILABLE" if not counts else "INSUFFICIENT_DATA" if minimum < baseline_days else "BASELINE_ONLY" if minimum < xgboost_days else "XGBOOST_ELIGIBLE"
    reason = {"UNAVAILABLE": "No observed imported history is available.",
              "INSUFFICIENT_DATA": f"Each included series needs at least {baseline_days} observed days for three seven-day origins.",
              "BASELINE_ONLY": f"At least one series has fewer than {xgboost_days} observed days; compare simple baselines only.",
              "XGBOOST_ELIGIBLE": "Candidate for XGBoost; actual calendar feature and origin coverage must also pass."}[status]
    return {"status": status, "can_train": status in {"BASELINE_ONLY", "XGBOOST_ELIGIBLE"}, "reason": reason,
            "minimum_history_days": minimum, "thresholds": {"baseline_days": baseline_days, "xgboost_days": xgboost_days},
            "heuristic_not_accuracy_guarantee": True}


def assess_eligibility(frame, quality, settings=None) -> dict:
    """Cheap calendar checks reject unusable aligned splits before queuing."""
    result = eligibility(quality, settings)
    if not result["can_train"]:
        return result
    end = max(frame.date)
    groups = [(key, set(group.date)) for key, group in frame.groupby("series_id", sort=True)]
    origins = [end - timedelta(days=offset) for offset in (21, 14, 7)]
    for origin in origins:
        if any(sum(day <= origin for day in days) < 7 or
               not any(origin < day <= origin + timedelta(days=7) for day in days) for _, days in groups):
            return result | {"status": "INSUFFICIENT_DATA", "can_train": False,
                             "reason": "The included series do not have usable aligned past history and observed labels at every common calendar origin."}
    if result["status"] == "XGBOOST_ELIGIBLE":
        origin = origins[0]
        complete = [sum(day <= origin and all(day - timedelta(days=lag) in days for lag in range(1, 29))
                        for day in days) for _, days in groups]
        if min(complete, default=0) < 14:
            result = result | {"status": "BASELINE_ONLY", "reason": "Too few complete 28-calendar-day feature windows at the earliest origin; compare baselines only."}
    return result


def _benchmark_identity(settings=None) -> tuple[dict, str]:
    archive, _, _ = paths(settings)
    if not archive.is_file():
        raise DatasetError("The public Favorita archive is unavailable.")
    if archive.stat().st_size > 512 * 1024 * 1024:
        raise DatasetError("The benchmark archive exceeds the bounded development size.")
    digest = checksum(archive)
    manifest = {"dataset_type": "favorita", "label": "PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET",
                "source": SOURCE_URL, "archive_name": archive.name, "archive_bytes": archive.stat().st_size,
                "archive_sha256": digest, "code_version": PIPELINE_VERSION,
                "granularity": "external store_nbr + product family + local date", "selection": FAVORITA_SELECTION,
                "target": "observed fractional sales", "future_covariates": "omitted; calendar and past targets only"}
    return manifest, hashlib.sha256(canonical_json(manifest)).hexdigest()


def _cache(settings, fingerprint: str) -> Path:
    return paths(settings)[1] / f"{fingerprint}.json"


def _validate_favorita_subset(frame: pd.DataFrame, quality: dict) -> None:
    """Warm caches obey the same deterministic source/coverage rules as scans."""
    expected = {f"store:{store}|family:{family}": (str(store), family)
                for store in FAVORITA_SELECTION["stores"] for family in FAVORITA_SELECTION["families"]}
    if (len(frame) > MAX_BENCHMARK_ROWS or set(frame.series_id) != set(expected)
            or any(item["missing_days"] or item["observations"] != FAVORITA_SELECTION["calendar_days"]
                   for item in quality["series"])):
        raise DatasetError("The selected benchmark must contain four complete contiguous calendar series.")
    for key, group in frame.groupby("series_id", sort=True):
        entity, family = expected[key]
        if set(group.entity) != {entity} or set(group["group"]) != {family}:
            raise DatasetError("The selected benchmark identities do not match its deterministic series.")
    if any(item["first_date"] != quality["first_date"] or item["last_date"] != quality["last_date"]
           for item in quality["series"]):
        raise DatasetError("The selected benchmark calendar coverage must align across series.")


def _cached_dataset(path: Path, fingerprint: str, settings=None, *, expected_manifest: dict) -> Dataset | None:
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        payload = value["payload"]
        if value["sha256"] != hashlib.sha256(canonical_json(payload)).hexdigest() or payload["fingerprint"] != fingerprint:
            return None
        manifest = payload["manifest"]
        if any(manifest.get(key) != expected for key, expected in expected_manifest.items()):
            return None
        source_rows = manifest["source_training_rows"]
        if isinstance(source_rows, bool) or not isinstance(source_rows, int) or not 840 <= source_rows <= 5_000_000:
            return None
        frame = _dates(pd.DataFrame(payload["observations"]))
        quality = audit_observations(frame, raw_records=source_rows)
        quality["store_count"] = int(frame.entity.nunique())
        _validate_favorita_subset(frame, quality)
        if any(manifest.get(key) != actual for key, actual in {
            "selected_rows": len(frame), "selected_series": quality["series_count"],
            "first_date": quality["first_date"], "last_date": quality["last_date"],
        }.items()):
            return None
        return Dataset("favorita", frame, manifest, fingerprint, quality, assess_eligibility(frame, quality, settings))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def load_favorita(settings=None) -> Dataset:
    manifest, fingerprint = _benchmark_identity(settings)
    cache = _cache(settings, fingerprint)
    cached = _cached_dataset(cache, fingerprint, settings, expected_manifest=manifest)
    if cached is not None:
        return cached
    archive_path, _, _ = paths(settings)
    pieces, source_rows = [], 0
    try:
        with ZipFile(archive_path) as archive:
            members = archive.infolist()
            if len(members) > 100 or len({item.filename for item in members}) != len(members):
                raise DatasetError("The benchmark archive has an unexpected structure.")
            if not {"train.csv", "test.csv", "stores.csv", "transactions.csv", "oil.csv", "holidays_events.csv"}.issubset(archive.namelist()):
                raise DatasetError("Required Favorita source members are missing.")
            info = archive.getinfo("train.csv")
            if info.file_size > 512 * 1024 * 1024 or info.flag_bits & 1:
                raise DatasetError("The training member exceeds safe development bounds.")
            with archive.open("train.csv") as source:
                for chunk in pd.read_csv(source, dtype="string", chunksize=50_000):
                    if list(chunk.columns) != ["id", "date", "store_nbr", "family", "sales", "onpromotion"]:
                        raise DatasetError("Favorita train.csv has an unexpected schema.")
                    source_rows += len(chunk)
                    mask = chunk.store_nbr.isin([str(x) for x in FAVORITA_SELECTION["stores"]]) & chunk.family.isin(FAVORITA_SELECTION["families"])
                    selected = chunk.loc[mask, ["id", "date", "store_nbr", "family", "sales"]].copy()
                    if len(selected):
                        pieces.append(selected)
                    if sum(len(piece) for piece in pieces) > 50_000 or source_rows > 5_000_000:
                        raise DatasetError("The benchmark source exceeds the bounded subset scan.")
    except (OSError, BadZipFile, UnicodeError, pd.errors.ParserError) as error:
        raise DatasetError("The public archive could not be read safely.") from error
    if not pieces:
        raise DatasetError("The deterministic benchmark series are unavailable.")
    selected = pd.concat(pieces, ignore_index=True)
    parsed = pd.to_datetime(selected.date, format="%Y-%m-%d", errors="coerce")
    if parsed.isna().any():
        raise DatasetError("The benchmark contains malformed selected-series dates.")
    end = parsed.max().date()
    start = end - pd.Timedelta(days=FAVORITA_SELECTION["calendar_days"] - 1)
    selected = selected.loc[parsed.dt.date >= start].copy()
    frame = _dates(pd.DataFrame({"series_id": "store:" + selected.store_nbr + "|family:" + selected.family,
                                "date": selected.date, "target": selected.sales,
                                "entity": selected.store_nbr, "group": selected.family}))
    quality = audit_observations(frame, raw_records=source_rows)
    quality["store_count"] = int(frame.entity.nunique())
    _validate_favorita_subset(frame, quality)
    if checksum(archive_path) != manifest["archive_sha256"]:
        raise DatasetError("The public archive changed during dataset validation.")
    manifest.update({"source_training_rows": source_rows, "selected_rows": len(frame),
                     "selected_series": quality["series_count"], "first_date": quality["first_date"],
                     "last_date": quality["last_date"], "schema": {"date": "ISO date", "series_id": "string", "target": "float64"},
                     "audit_scope": "Full training-member schema/row count; target/date quality and evaluation apply only to the deterministic selected series.",
                     "excluded": ["Kaggle unlabeled test.csv", "onpromotion", "oil", "transactions", "holidays"]})
    records = frame.assign(date=frame.date.map(date.isoformat)).to_dict("records")
    payload = {"fingerprint": fingerprint, "manifest": manifest, "observations": records}
    atomic_json(cache, {"payload": payload, "sha256": hashlib.sha256(canonical_json(payload)).hexdigest()})
    return Dataset("favorita", frame, manifest, fingerprint, quality, assess_eligibility(frame, quality, settings))


def load_store_history(store_id: int, session, settings=None) -> Dataset:
    """Caller supplies a server-verified store; every read is explicitly scoped."""
    from app.models.imports import HistoricalSale
    from app.models.inventory import Product

    if not isinstance(store_id, int) or isinstance(store_id, bool) or store_id <= 0 or session is None:
        raise DatasetError("An authenticated current-store database session is required.")
    statement = (select(HistoricalSale, Product.sku, Product.category_id)
                 .join(Product, (Product.id == HistoricalSale.product_id) & (Product.store_id == HistoricalSale.store_id))
                 .where(HistoricalSale.store_id == store_id, HistoricalSale.source_kind == "IMPORTED_HISTORY")
                 .order_by(HistoricalSale.id).limit(MAX_STORE_ROWS + 1))
    rows = session.execute(statement).all()
    if len(rows) > MAX_STORE_ROWS:
        raise DatasetError("Store history exceeds the 100,000-line development resource limit.")
    daily, identities = {}, []
    for sale, sku, category_id in rows:
        key = (sale.product_id, sale.sale_date)
        # The catalog has current category metadata, not historical as-of
        # snapshots. Do not treat a possibly later reclassification as a known
        # covariate at an old backtest origin.
        previous = daily.get(key, {"total": Decimal(0), "entity": str(sale.product_id), "group": "category-not-used-without-asof-history"})
        previous["total"] += sale.quantity
        daily[key] = previous
        identities.append([sale.id, sale.product_id, sale.sale_date.isoformat(), str(sale.quantity), sale.source_kind,
                           sale.source_system, sale.invoice_number, sale.line_number, sale.dataset_import_id,
                           sale.source_row_number, sale.value_hash, sku, category_id])
    fingerprint = hashlib.sha256(canonical_json({"version": PIPELINE_VERSION, "store_id": store_id, "rows": identities})).hexdigest()
    records = [{"series_id": f"product:{product_id}", "date": day.isoformat(), "target": str(value["total"]),
                "entity": value["entity"], "group": value["group"]} for (product_id, day), value in daily.items()]
    frame = _dates(pd.DataFrame(records, columns=["series_id", "date", "target", "entity", "group"]))
    quality = audit_observations(frame, raw_records=len(rows))
    quality["store_count"] = 1 if rows else 0
    import_ids = sorted({row[0].dataset_import_id for row in rows})
    manifest = {"dataset_type": "store_history", "label": "CURRENT STORE HISTORICAL SALES", "store_id": store_id,
                "granularity": "authenticated current store + product/SKU + local date", "code_version": PIPELINE_VERSION,
                "source": "historical_sales", "source_kinds": ["IMPORTED_HISTORY"], "raw_records": len(rows),
                "selected_rows": len(frame), "source_import_ids": import_ids[:100],
                "source_import_count": len(import_ids), "source_import_ids_truncated": len(import_ids) > 100,
                "precision": "Decimal aggregation before float64 ML conversion; money is never a feature or modified.",
                "category_policy": "Current category metadata is fingerprinted but omitted as a feature because no historical as-of category snapshots exist.",
                "future_covariates": "omitted; price, promotion and stock availability are unknown at origin"}
    return Dataset("store_history", frame, manifest, fingerprint, quality, assess_eligibility(frame, quality, settings))


def dataset_manifest(dataset_type: str, store_id: int, session=None, settings=None, *, reviewed_dataset_id=None) -> dict:
    if dataset_type == "reviewed_sales":
        from app.ml.reviewed_data import load_reviewed_dataset

        if reviewed_dataset_id is None:
            raise DatasetError("The reviewed origin requires an explicit approved dataset identity.")
        return describe(load_reviewed_dataset(store_id, reviewed_dataset_id, session, settings))
    try:
        if dataset_type == "favorita":
            manifest, fingerprint = _benchmark_identity(settings)
            cached = _cached_dataset(_cache(settings, fingerprint), fingerprint, settings, expected_manifest=manifest)
            if cached is not None:
                return describe(cached)
            return {"dataset_type": dataset_type, "available": True, "fingerprint": fingerprint,
                    "provenance": manifest, "selection": FAVORITA_SELECTION,
                    "quality": {"raw_records": None, "observations": None, "series_count": None, "store_count": None,
                                "first_date": None, "last_date": None, "warnings": ["Exact selected coverage will be audited by the worker before training."]},
                    "eligibility": {"status": "AUDIT_REQUIRED", "can_train": True,
                                    "reason": "The worker must validate the complete deterministic subset before training."}}
        if dataset_type == "store_history":
            return describe(load_store_history(store_id, session, settings))
        raise DatasetError("Unsupported dataset type.")
    except DatasetError as error:
        return {"dataset_type": dataset_type, "available": False, "fingerprint": None, "provenance": {},
                "quality": {"observations": None, "series_count": None, "store_count": None, "warnings": []},
                "eligibility": {"status": "UNAVAILABLE", "can_train": False, "reason": str(error)}, "error": str(error)}


def describe(dataset: Dataset) -> dict:
    return {"dataset_type": dataset.dataset_type, "available": True, "fingerprint": dataset.fingerprint,
            "provenance": dataset.manifest, "quality": dataset.quality, "eligibility": dataset.eligibility}


def load_dataset(dataset_type: str, store_id: int, session=None, config=None, settings=None, *, reviewed_dataset_id=None) -> Dataset:
    if dataset_type == "reviewed_sales":
        from app.ml.reviewed_data import load_reviewed_dataset

        if reviewed_dataset_id is None:
            raise DatasetError("The reviewed origin requires an explicit approved dataset identity.")
        return load_reviewed_dataset(store_id, reviewed_dataset_id, session, settings)
    if dataset_type == "favorita":
        return load_favorita(settings)
    if dataset_type == "store_history":
        return load_store_history(store_id, session, settings)
    raise DatasetError("Unsupported dataset type.")
