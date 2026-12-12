# Favorita benchmark: isolated Phase 6 development dataset

Initially inspected on 2026-11-01; the implemented staging command was verified
again on 2026-11-02. The existing archive stays in the parent workspace:
`../store-sales-time-series-forecasting.zip`. Phase 6 streams a bounded benchmark
subset directly from the ZIP and caches only its derived observations. Archive
members are never extracted, and benchmark observations are never imported into
the operational MySQL tables or converted into product transactions.

This is the public [Kaggle Store Sales - Time Series Forecasting dataset](https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data).
The store/family forecasting task is separate from SmartStock's product-level
transaction import. The following schema and sizes were inspected directly from
the local ZIP directory and bounded header/sample reads.

## Observed archive

- Archive size: 22,416,355 bytes.
- SHA-256: `12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
- `train.csv`: 121,800,373 uncompressed bytes; columns `id`, `date`, `store_nbr`,
  `family`, `sales`, `onpromotion`.
- `test.csv`: 1,022,269 bytes; `id`, `date`, `store_nbr`, `family`, `onpromotion`.
- `stores.csv`: 1,387 bytes; `store_nbr`, `city`, `state`, `type`, `cluster`.
- `transactions.csv`: 1,552,637 bytes; `date`, `store_nbr`, `transactions`.
- `holidays_events.csv`: 22,309 bytes; `date`, `type`, `locale`, `locale_name`,
  `description`, `transferred`.
- `oil.csv`: 20,580 bytes; `date`, `dcoilwtico`.
- `sample_submission.csv`: 342,153 bytes; `id`, `sales`.

The inspected training sample has a store number and product family, not a SKU,
barcode, invoice/line identifier, unit price or physical inventory batch. Family
sales cannot be distributed to arbitrary individual products. The separate
transactions file has store/date counts and cannot supply missing product lines.
Sample-submission values are a submission layout, not observed store sales.

## Boundary with the import application

Operational imports require current-store product identities and original source
transaction keys. Favorita should not be passed through those endpoints with
invented SKUs, invoices, costs or stock receipts. Public benchmark store numbers
are not internal `stores.id` values. Product families are not proof that a store's
catalog category has the same meaning. A count-like promotion field is not a
product transaction's boolean promotion indicator without an explicit definition.

The full training CSV also exceeds the application's bounded row/file workflow.
Changing upload limits to accommodate the benchmark would not solve its different
granularity or missing provenance. Keep benchmark data separate from live-store
historical data and future POS data.

## Implemented staging and provenance

The deterministic CPU development subset contains external stores **1 and 2**,
families **BREAD/BAKERY and DAIRY**, and the final **210 calendar days** of the
selected labeled training series. The verified local source yields **840
observations across four series**, covering **2017-01-18 through 2017-08-15**.
All four series contain 210 aligned observations with no missing dates,
duplicate series/date keys, negative targets or zero-sale dates in this subset.
Fractional sales remain float64 targets; no conversion to integer item counts is
made. These selected-series audit results do not describe the full dataset.

`app/ml/data.py` reads `train.csv` in 50,000-row chunks with explicit string
input dtypes, validates its header, and counts **3,000,888 source training rows**.
It retains only the selected store/family rows and final date window. Bounds
include a 512 MiB archive/training-member limit, at most 100 unique ZIP members,
at most 5,000,000 scanned rows, 50,000 intermediate selected rows, and 10,000
final benchmark observations. Selected target/date quality, calendar coverage
and the four exact series identities are validated before training. Other
members receive bounded schema/sample inspection; they are not fully audited
or included as model features.

The ignored cache is
`data/processed/benchmarks/favorita/<dataset-fingerprint>.json`. Its manifest
records the original archive checksum/size/name, source URL, selection,
granularity, date coverage, schema, row counts and pipeline version
`phase6-origin-v1`. The fingerprint covers immutable source identity and the
selection/version; a separate payload checksum detects damaged cache bytes.
Warm-cache reads also validate source provenance, row bounds, identities and
aligned calendar coverage. Invalid caches are rebuilt from the source. These
checks protect reproducibility and accidental corruption; the local cache is
not an authenticated artifact received from an external party.

No source files are copied into `data/raw`, and no public data is written to
`historical_sales`, `dataset_imports`, products, categories, inventory or store
identities. The public manifest uses external store identifiers only. Benchmark
artifacts use the ignored namespace `python/app/ml/artifacts/favorita/<run-id>/`.
Store-history models use `python/app/ml/artifacts/stores/<internal-store-id>/<run-id>/`
and have independent source fingerprints. Both remain experimental and inactive.

The original dataset's Kaggle terms and access requirements still apply;
recording its public source URL does not grant a new redistribution license.

## Evaluation boundary

The bounded preset compares last observed sales, a fixed average over observed
dates in the preceding seven calendar days, seasonal naive with a seven-day lag,
and XGBoost when history and complete feature windows are sufficient. Features
contain calendar values, past-only categorical encodings, calendar lags
1/7/14/28 and shifted mean/standard-deviation windows 7/14/28. Promotion, oil,
transaction counts and holidays are omitted because their availability and
historical semantics are not established at each forecast origin. The unlabeled
Kaggle `test.csv` and `sample_submission.csv` supply no training targets.

Three common chronological origins use expanding training history and seven
calendar days of recursive predictions. For this archive, validation origins
are **2017-07-25 and 2017-08-01**; the final holdout origin is **2017-08-08**,
with observed test labels **2017-08-09 through 2017-08-15**. Every fitted
transformation and target-derived feature sees only dates at or before its
origin. Later forecast steps consume prior predictions, never future actuals.
Candidate selection uses pooled validation MAE before final holdout scoring.

MAE, RMSE, WAPE and signed mean bias are recorded overall and per series.
WAPE is null when the observed-sales denominator is zero. Missing future labels
are masked equally across candidates instead of filled with zero. Missing
exports, closures and stockouts cannot be distinguished from this input, so
results describe observed sales rather than unconstrained customer demand.
This small family-level benchmark is not evidence of SKU-level accuracy or
production readiness. No operational forecast or reorder recommendation is
created by Phase 6.

## Repeat the read-only inspection

From Git Bash:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/inspect_favorita.py
# Or supply the existing ZIP path explicitly:
python scripts/inspect_favorita.py "../../store-sales-time-series-forecasting.zip"

# Audit/cache the deterministic development subset only; no model training:
python scripts/inspect_favorita.py --stage
```

The helper hashes the archive using 1 MiB reads, inspects its directory, and reads
at most 64 KiB per CSV member for its header and two sample rows. It never extracts
members, mutates the archive or connects to the database. Without `--stage` it
does not write any files. With `--stage` it additionally streams the bounded
training subset, validates it and writes only the ignored derived JSON cache.
Use the authenticated ML interface and a running Celery worker to queue model
training; the inspection command never queues jobs or registers model versions.
