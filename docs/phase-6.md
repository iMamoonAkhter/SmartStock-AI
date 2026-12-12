# Phase 6: isolated forecasting experiments

Implementation date: 2026-11-02 (Asia/Karachi).

Phase 6 adds real, bounded seven-day forecasting experiments, not operational
forecasting or automatic replenishment. Favorita benchmark observations and
current-store imported history have distinct adapters, provenance, namespaces
and UI labels. ADMIN reviews a dataset fingerprint, confirms CPU work, and a
separate Redis/Celery worker persists stages, evaluation and an inactive model
version. No authentication system, operational import pipeline, stock writer
or Node business logic was replaced. Phase 7 is not started.

## Verification status

**Phase 6 is complete.** Automated tests, real worker/restart integration and
preservation checks passed. Browser visual verification remains unavailable as
described below; no rendered walkthrough is claimed.

- Full Python backend: **682 passed, zero skipped**, in 212.27 seconds. This
  includes the existing 527 tests plus 155 ML pipeline/cache/job tests. One
  existing Starlette/httpx deprecation warning remains; no test failed.
- Final frontend: **236 passed in 11 files**, in 85.11 seconds; production
  build passed in 2.57 seconds (2,878 modules). Lint passed. No application
  source changes followed this final test/build run.
- Node integration service: **8 passed**, rerun successfully after completion
  of the backend work (unchanged source).
- Additive migration `20261102_01` applied; Alembic head and schema-drift check
  passed. There are nineteen application tables plus `alembic_version`.
- Three real HTTP -> Redis -> Celery experiments completed, including Favorita
  before and after an actual FastAPI/worker restart, plus a clearly synthetic
  isolated store-history experiment. All stages, hashes, results and identical
  request-key replay were checked. The live verifier exited successfully.
- Exact operational-row snapshots matched before/after training. Existing store
  history remained honestly empty/ineligible; the synthetic store retained its
  exact physical 20.000 stock while training and was removed by guarded cleanup.
- Ruff passed for backend ML code and verification helpers. Final Alembic head
  is `20261102_01`; `alembic check` reported no new upgrade operations.
- Eight distinct ML read paths returned 200 through the real frontend proxy,
  including dataset review, completed run/model lists and details, metrics and
  84-row historical evaluation. Both public benchmark model versions remain saved.

Current services:

- Docker Compose syntax passed (`config --quiet`). MySQL and Redis are running
  and healthy, bound to 127.0.0.1 on host ports 23306 and 6379. Their original
  named volumes retain creation timestamp `2026-10-30T17:46:03Z`.
- FastAPI serves version 0.6.0 at 127.0.0.1:8000 with real MySQL/Redis readiness;
  the restarted dedicated Celery worker successfully processed the second public
  task. Node remains available at 127.0.0.1:3001.
- React development server and real API proxies use port 55173 on this host.
  Default 5173 remains configured; Windows reserves its containing port range.
- Native/browser automation inventory returned no apps or browsers and reported
  the native pipe/browser access host unavailable. A rendered browser walkthrough
  could not run. Component tests, production build and real proxy/HTTP checks
  passed; they do not substitute for claiming a visual walkthrough occurred.

Live task/artifact evidence and all candidate metrics are recorded below.

## Preserved foundation and file inventory

The Phase 6 preservation baseline records SHA-256 for existing source/configuration
files in ignored `data/processed/phase6-preservation-baseline.json`. Installed
environments, package manifests/lockfiles, requirements, private environment
files, previous migrations and user datasets are retained. The original archive
is read in place. No dependency installation or update was required.

Final file comparison found **182 original files, zero missing**. All **30
critical private-environment, dependency-manifest/lockfile, original migration/
model, Node and infrastructure configuration files** matched their baseline
hashes. Private `.env` files were unchanged. The original archive's bytes and
SHA-256 matched the value below. A scan of 224 source/documentation/build/log
files found no configured-secret matches. No existing container or named volume
was deleted. After the full backend run, hashes for **all sixteen original
tables matched exactly**, including every original identity field: one store,
one user, one membership, and the original empty operational catalogs/inventory/
import/history tables. Original column names were preserved and the migrated
schema has no Alembic drift. The only retained new business-adjacent records are
completed benchmark runs 62/64, inactive model versions 7/9 and their evaluations;
synthetic verification stores, source imports, inventory and artifacts were
cleaned.

New backend code and tests:

```text
python/alembic/versions/20261102_01_ml_experiments.py
python/app/api/routes/ml.py
python/app/ml/__init__.py
python/app/ml/data.py
python/app/ml/features.py
python/app/ml/pipeline.py
python/app/models/ml.py
python/app/schemas/ml.py
python/app/services/ml.py
python/app/workers/ml_tasks.py
python/scripts/verify_ml_flow.py
python/tests/test_ml_cache.py
python/tests/test_ml_jobs.py
python/tests/test_ml_pipeline.py
```

New frontend code and tests:

```text
frontend/src/api/ml.js
frontend/src/features/ml/format.js
frontend/src/features/ml/MlShared.jsx
frontend/src/features/ml/MlResults.jsx
frontend/src/features/ml/MlFlow.test.jsx
frontend/src/pages/MlPage.jsx
frontend/src/pages/MlRunsPage.jsx
frontend/src/pages/MlModelsPage.jsx
frontend/src/store/useTrainingIntent.js
```

Modified existing files:

```text
README.md
docs/api/README.md
docs/architecture/README.md
docs/datasets/favorita.md
frontend/README.md
frontend/src/layouts/AuthenticatedLayout.jsx
frontend/src/routes/AppRoutes.jsx
python/.env.example
python/app/core/config.py
python/app/main.py
python/app/models/__init__.py
python/app/workers/celery_app.py
python/scripts/inspect_favorita.py
python/tests/test_schema.py
```

This report is also new. Generated benchmark cache, preservation/evidence JSON,
model artifacts, test caches and logs are ignored local output rather than source
or a supplied production dataset. Existing ignored data is not removed.

## Database and ownership

Migration `20261102_01` follows `20261101_01` and creates only three tables and
their indexes/constraints. It does not alter or drop the prior sixteen tables.
Unexpected existing ML table names stop upgrade; downgrade refuses populated
tables to preserve experiment provenance.

- `ml_training_runs` stores initiating store/admin, source fingerprint/snapshot,
  immutable request hash/key/configuration, real task UUID, durable stage history,
  heartbeat/claim/active slot, UTC timestamps, runtime, safe error and selection.
  Actor/store/request uniqueness makes retries idempotent. A unique nullable
  active slot admits at most one globally queued/running experiment.
- `ml_model_versions` stores one version per completed run, composite store/run
  ownership, granularity, native format, relative artifact references/checksums,
  features/encoders/configuration/dependencies, metrics and selected candidate.
  A check constraint requires `EXPERIMENTAL_NOT_ACTIVATED`.
- `ml_evaluation_results` stores one bounded JSON evaluation per run with a
  composite store/run foreign key. It contains observed comparisons, validation/
  test/per-series metrics, quality, splits, candidates and warnings.

FastAPI remains the sole business-data owner. Worker source extraction uses
MySQL read-only transactions and rejects dirty/new/deleted ORM state. Progress
and result writes use separate sessions. Training does not write products,
categories, suppliers, imported sales, batches, movements, receipts or adjustments.
Express remains an external-adapter foundation and has no training/database logic.

Every ML API requires a live ADMIN membership. Current-store scope is derived on
the server, never accepted in request bodies. Store-history runs are shared only
within their store; public-benchmark runs additionally require their initiating
administrator. Hidden/foreign records return 404. CASHIER receives 403. Worker
claims, heartbeats and final persistence recheck permission.

## Dataset inspection and actual development subset

Source: the existing public [Kaggle Store Sales - Time Series Forecasting
dataset](https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data).
Its local archive remains at:

```text
D:/WEB Dev/AI Full Stack Application Projects/store-sales-time-series-forecasting.zip
```

- Archive bytes: **22,416,355**.
- Archive SHA-256:
  `12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
- `train.csv` schema: `id,date,store_nbr,family,sales,onpromotion`.
- Other inspected members: `test.csv`, `stores.csv`, `transactions.csv`,
  `holidays_events.csv`, `oil.csv`, `sample_submission.csv`.
- Actual granularity: external benchmark store + product family + local date.
  Family aggregates do not identify a SKU, transaction line or inventory batch.

The deterministic CPU development subset scans the 3,000,888-row training member
in 50,000-row chunks, retaining external stores **1, 2**, families
**BREAD/BAKERY, DAIRY**, and their latest **210 calendar days**.
The resulting **840 observations / 4 series** cover **2017-01-18 through
2017-08-15**. These four series are complete daily observations; observed zero
sales remain valid. The actual selected-subset audit found **0 missing calendar
days, 0 duplicate series/date keys, 0 malformed dates, 0 negative targets**, and
**0% zero-sale observations**; none of these four series is classified
intermittent. Fractional sales are retained as float64, not cast to integer.
Schema/row-count scanning covers the source member; target/date quality auditing
and reported evaluation apply to this selected subset, not every family/store.

Derived benchmark-only cache is written beneath ignored
`data/processed/benchmarks/favorita/<fingerprint>.json`. It contains source URL,
archive checksum, pipeline version, selection, schema, counts/dates, selected
observations and a payload checksum. Invalid cache content is not trusted.
`test.csv` has no target and is excluded from accuracy evaluation. Oil,
transactions, holidays and promotion are inspected but not model inputs.
No benchmark record is passed through operational product/supplier/sales imports;
no fabricated SKU, invoice, price, stock receipt or store mapping is created.

The current-store adapter independently reads only `IMPORTED_HISTORY` rows for
the authenticated store and joins its products. It aggregates quantities by
product/day using Decimal before float64 conversion. Its fingerprint includes
store, original source-line/import identity, quantities, provenance and catalog
identity. No money is a target or feature. Current category is fingerprinted but
excluded as a historical predictor because no as-of category snapshot exists.
An empty store remains unavailable/insufficient; public benchmark success does
not grant local-store eligibility or imply SKU-level accuracy.

## Features, preprocessing and leakage controls

Twenty explicitly ordered features are persisted with the model:

```text
weekday, month, year, day_of_month, weekend, month_start, month_end,
series_code, entity_code, group_code,
lag_1, lag_7, lag_14, lag_28,
mean_7, std_7, mean_14, std_14, mean_28, std_28
```

Calendar features are known for each target day. Encoders are fitted only on
observations at or before the current forecast origin. Lags refer to exact
calendar days. Rolling mean/population standard deviation windows exclude the
target/current day and use strictly past known values. Fit rows need a contiguous
observed 28-day window; unknown calendar days remain unknown, never zero. Later
recursive forecast steps consume earlier predictions, never future actual sales.
Features do not use full-dataset target encoding, future labels, later category
reclassification, unknown future price/promotion, oil or stock availability.

Data validation rejects malformed dates, nonfinite/negative targets, duplicate
series/date keys and resource-limit violations. Reports show date coverage,
missing days, zero-sale/intermittency rates and series counts. All candidates use
the identical observed-label mask. Sparse/misaligned series may be ineligible or
baseline-only; the application does not silently drop a product to improve scores.

Default minimum observed history is 30 days per included series for baseline
evaluation and 90 for XGBoost consideration. Usable aligned origins and enough
complete feature rows are also required. These are documented development
heuristics, not statistical accuracy guarantees. They may be configured more
conservatively through server settings.

## Candidates, chronological evaluation and selection

Each experiment evaluates:

1. `last_observed`: last actual value known at the origin, repeated for the week.
2. `moving_average_7`: fixed mean of observed calendar days in the seven-day
   window ending at the origin; never updated with future actuals. If the entire
   preceding calendar week is unknown, it falls back to last observed.
3. `seasonal_naive_7`: value seven calendar days earlier, with the documented
   last-observed fallback where absent.
4. `xgboost`, only when eligible: squared-error CPU regressor, 60 estimators,
   depth 3, learning rate 0.08, `hist` trees, one thread, seed 42, no search loop.

Predictions are clipped to nonnegative values before metrics. There is no
unbounded grid search, GPU requirement or full-Favorita training claim.

The three common fixed origins expand training history without random shuffling:

- Validation origin **2017-07-25** forecasts **2017-07-26..2017-08-01**.
- Validation origin **2017-08-01** forecasts **2017-08-02..2017-08-08**.
- Final test origin **2017-08-08** forecasts **2017-08-09..2017-08-15**.

Each validation fold has 28 observed labels (56 pooled); test has 28. The three
origin fits contain **644, 672, 700** past-only feature rows respectively.
Calendar/observed coverage and cutoffs are saved. There is no extra embargo:
all fit targets/features are bounded by the origin and each target week's
forecast is recursive from that fixed origin. The later validation fold may use
previously observed first-fold labels because time has genuinely advanced.
The candidate with the lowest pooled **validation MAE** wins before test scoring;
ties prefer the simpler listed baseline. Final test never selects or tunes it.

Persisted metrics are MAE, RMSE, WAPE (%) and signed mean bias
`mean(predicted - actual)` in sales units, overall and per series. WAPE with a
zero actual denominator is null/undefined. No unsupported accuracy percentage
or fabricated future-demand value is shown. Comparison rows retain origin,
target date, series, observed actual and each evaluated candidate's prediction.

### Actual Redis/Celery metrics

The following values are from persisted live Favorita run **62**, rounded to five
decimal places for display. Validation pools 56 observed labels, test uses 28;
each candidate has the same labels. WAPE is percent; other metrics use sales
units. Signed bias is mean(predicted - actual).

```json
{
  "validation": {
    "last_observed":    {"mae":86.60536,"rmse":122.99181,"wape":14.10452,"bias":15.84943},
    "moving_average_7": {"mae":80.94967,"rmse":115.13411,"wape":13.18344,"bias":14.92661},
    "seasonal_naive_7": {"mae":48.63946,"rmse":66.71954,"wape":7.92141,"bias":14.92661},
    "xgboost":          {"mae":46.92614,"rmse":64.62918,"wape":7.64237,"bias":22.77023}
  },
  "test": {
    "last_observed":    {"mae":96.02568,"rmse":126.47696,"wape":17.52561,"bias":-0.31318},
    "moving_average_7": {"mae":101.99515,"rmse":132.44167,"wape":18.61510,"bias":58.49228},
    "seasonal_naive_7": {"mae":90.05421,"rmse":126.82082,"wape":16.43576,"bias":58.49228},
    "xgboost":          {"mae":64.44618,"rmse":96.71152,"wape":11.76205,"bias":50.72350}
  }
}
```

XGBoost won because its pooled validation MAE **46.92614** was below seasonal
naive **48.63946** and the other baselines; final test was untouched during
selection. The later independent worker run **64** reproduced every overall and
per-series metric and the exact native model checksum. There are 84 saved
comparison rows per benchmark run (56 validation + 28 test). Full precision and
per-series metrics remain in the saved API results and ignored local evidence:

```text
data/processed/phase6-live-evidence-f5e53250bb46483097b60f63f2db754c.json
```

These measurements describe this public four-series backtest, not current-store
SKU quality or latent customer demand. Seasonal naive beat XGBoost on some
individual series; the selected global candidate is determined only by pooled
validation MAE. There is no universal XGBoost superiority claim.

### Live tasks, runtimes and persisted native artifacts

Run **62**, Favorita before restart:

- Actual task UUID `6511ee41-534a-4e78-9ef5-2bf931deaec4`; QUEUED response took
  0.602 seconds. Persisted run runtime **5.298 seconds**, pipeline runtime
  **3.614 seconds** (Celery task wall time approximately 5.35 seconds).
- Model version **7**, format `xgboost-json`, inactive.
- Manifest `favorita/62/manifest.json`, SHA-256
  `339638481cba2a1a0322925f1be22b4fd69dd3bef51e671364f9660d6fdbf819`.
- Native model `favorita/62/model.json`, SHA-256
  `93de5053aa38c46f8e4ce3560de74516ded190d2d22e3526a186fdb68ef688d1`.

Run **63**, explicitly **SYNTHETIC TEST FIXTURE** store history:

- Actual task UUID `d0a82e95-8d89-45d1-a609-d67ff104a95e`; persisted run
  runtime **0.776 seconds** (Celery wall time approximately 0.81 seconds).
- 280 imported source rows/daily observations, two products, 140 days each,
  **2025-01-01..2025-05-20**; fractional `.125` quantities were retained.
- Validation/test evaluated all four candidates with 28/14 labels and 42 saved
  comparison rows. XGBoost won on synthetic validation MAE 0.51066; its synthetic
  test MAE was 0.52847. This is a functional fixture, never evidence of real-store
  accuracy.
- Exact operational hashes, inventory balances and 20.000 physical stock were
  unchanged by training. Cross-store/public-run 404 and CASHIER 403 were checked.
  Only this UUID-owned synthetic store, records and checked artifact namespace
  were cleaned; the original store and public results were retained.

After the verifier paused at RESTART_READY, only this project's FastAPI and
Celery worker were restarted. Old completed metadata remained readable and a
new real task ran through the restarted worker:

- Run **64**, task UUID `9926d1a9-59de-489c-bc84-65d9badd0ccc`; QUEUED response
  took 0.394 seconds. Persisted run runtime **4.316 seconds**, pipeline runtime
  **3.086 seconds** (Celery task wall time approximately 4.37 seconds).
- Model version **9**, manifest `favorita/64/manifest.json`, SHA-256
  `5b5f7b7f80ad3b296d8942269a7d4254b549426e6174039b13f2b83ad692ba98`.
- Native `favorita/64/model.json` has the same verified native SHA-256 as run 62.
  Both completed benchmark versions remain persisted for the original initiating
  administrator, with `EXPERIMENTAL_NOT_ACTIVATED`.

The source fingerprint for both is
`32503cb267da46ed452d9fad00caff6432f06fe82afa544a0b74af45b1a6b6d4`.
Saved dependency versions are Python 3.13.5, NumPy 2.5.4, Pandas 3.1.0,
Scikit-learn 1.9.1 and XGBoost 3.4.1; no packages were changed for this phase.

## Real task lifecycle and artifact safety

The API persists QUEUED plus one immutable source fingerprint and publishes the
actual `smartstock.ml.train_model` task UUID to Redis queue `smartstock_ml`.
Worker progress is durable:

```text
QUEUED -> VALIDATING -> PREPROCESSING -> TRAINING -> EVALUATING -> SAVING
       -> COMPLETED or FAILED
```

MySQL is the source of truth, not a volatile in-process dictionary or Celery
result backend. A unique global active slot bounds admission. A MySQL named
execution lock, per-run claim token, current ADMIN checks and heartbeat fence
duplicate delivery/stale workers. Same-key retries return the original result;
a changed request/fingerprint conflicts. Redis acknowledgement failure cannot
overwrite a worker that already claimed/completed. Source lineage is rechecked
in a fresh read transaction before registration, avoiding stale repeatable-read
snapshots. Explicit expired-lease recovery refuses a live execution lock and
never automatically restarts training.

Default bounds are one global active run, 100 store series, 100,000 imported
source lines, 5,000 comparison rows, 5 MiB evaluation JSON, and 1,800 seconds
cooperative worker time. Heartbeats run every 10 seconds; stale threshold is 120.
A blocking native fit cannot be forcibly interrupted by the solo pool; its
deadline is checked when control returns. These are local development controls,
not production job isolation or a Celery-on-Windows support claim.

Artifacts live under ignored `python/app/ml/artifacts`:

```text
favorita/<run_id>/manifest.json
favorita/<run_id>/model.json                    # when XGBoost was evaluated
stores/<store_id>/<run_id>/manifest.json
stores/<store_id>/<run_id>/model.json           # when XGBoost was evaluated
```

A controlled JSON manifest includes schema/pipeline version, native model hash,
features, encoders, configuration, dependencies, lineage/fingerprint, split
definitions, validation selection and metrics. Baseline-only runs use
`baseline-json`; eligible runs retain the evaluated `xgboost-json` model even
if a baseline wins validation. The selected candidate remains the recorded
winner; model format never means automatic XGBoost selection or activation.
Directories publish atomically with no overwrite. Loaders validate containment,
schema, reference and checksums; arbitrary filenames/paths, pickle/Joblib and
uploaded model execution are unsupported. Models remain
`EXPERIMENTAL_NOT_ACTIVATED`. A failure after artifact publication can leave an
unregistered inactive artifact for operator inspection; no stock/model activation
occurs. There is no public raw-artifact download endpoint.

## API and React workflows

Ten ML operations are added; [exact HTTP contracts](api/README.md#phase-6-ml-experiments)
document bodies, shapes, permissions and failure codes:

```text
GET  /api/ml/datasets
GET  /api/ml/datasets/eligibility
POST /api/ml/training-runs
GET  /api/ml/training-runs
POST /api/ml/training-runs/recover-stale
GET  /api/ml/training-runs/{run_id}
GET  /api/ml/training-runs/{run_id}/metrics
GET  /api/ml/training-runs/{run_id}/evaluation
GET  /api/ml/models
GET  /api/ml/models/{version_id}
```

ADMIN pages `/app/ml`, `/app/ml/train`, `/app/ml/runs`,
`/app/ml/runs/:runId`, `/app/ml/models` reuse the existing React JavaScript,
Axios, Zustand, React Query, route guards, components, palette and notifications.
The UI clearly separates PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET from
CURRENT STORE HISTORICAL SALES. Empty/loading/unavailable/insufficient states
come from real APIs. CPU confirmation freezes the reviewed fingerprint/UUID;
uncertain retries preserve that exact intent in session memory. Logout or
store/session changes clear it and guard against delayed responses. After a
browser reload, sign in and review saved run history before making another intent.

Active runs poll real persisted stages every two seconds, with no fake percentage.
Metrics compare only evaluated candidates and preserve baseline winners. The
historical backtest chart selects one series and origin and has an accessible
actual-versus-prediction table. This is not an operational future forecast chart.
All completed models are explicitly inactive. No fake local history, sales,
accuracy, progress, recommendations or dashboard statistics are generated.

## Exact Git Bash development commands

Use the existing environments. Keep current private credentials; the setup helper
creates only missing configuration and must not reset existing accounts/volumes.
Infrastructure is MySQL **23306** and Redis **6379**, both loopback-bound.

Terminal 1, infrastructure and migration:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/check_ports.py --infrastructure
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps
cd python
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
```

If this project's containers are already healthy, reuse them; their occupied
ports are expected. Never stop another project's service or remove a volume.
Use Docker Desktop's installed CLI path if Git Bash PATH is stale.

Terminal 2, FastAPI:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

Terminal 3, actual Windows development worker:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

The command does not enable Celery Beat. The solo pool is a Windows development
workaround, not supported production Celery deployment; the
[official Celery FAQ](https://docs.celeryq.dev/en/stable/faq.html#windows) states
that Windows is unsupported. The working local command is verified here, but
Linux worker deployment/isolation must be reviewed separately for production.
Terminal 4, Node:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev
```

Terminal 5, React:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev
# On this host only, Windows reserves default 5173; use the explicit override:
FRONTEND_PORT=55173 npm run dev
```

Use one React command, not both simultaneously. Default URL is
`http://localhost:5173`; the current host uses `http://localhost:55173`.
Swagger is `http://localhost:8000/docs`, Express health is
`http://localhost:3001/health`. Existing proxy rules still route `/api` to FastAPI
and `/integrations` to Express. ML uses that same API client, no separate origin.

Verify through the current frontend port:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
```

For actual ML, sign in as your existing ADMIN, open `/app/ml`, review the dataset,
confirm one experiment, then inspect saved stages, candidate metrics and version
metadata. Do not replace an empty store with synthetic sample data. The dedicated
live verifier is a development-only trusted operator check using precisely owned
synthetic fixtures. Its tested command was:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/verify_ml_flow.py --frontend-url http://127.0.0.1:55173 --pause-for-restart
```

It uses a locally issued in-memory token for an existing active ADMIN's public
benchmark experiment without resetting credentials, then real login for its
isolated synthetic store. It prints no password/token. After RESTART_READY,
restart only this project's API and worker using the commands above, then press
Enter in the verifier. Successful public benchmark runs remain saved for that
original ADMIN; precisely owned synthetic rows/artifacts are removed only after
ownership checks. Repeating this verifier creates real new public experiment
metadata/artifacts and consumes bounded CPU; it is not an ordinary unit test.

Tests (from the existing Python directory):

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m pytest -q
cd ../nodejs
npm test
cd ../frontend
npm test -- --maxWorkers=1
npm run build
npm run lint
```

This host's default Windows temporary directory caused a pre-existing pytest
setup permission error. The successful final full run used absolute project
paths for both pytest temporary files and its cache. Use fresh generated paths
beneath ignored project output instead of changing system ACLs:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
verification_tag=$(date +%Y%m%d%H%M%S)
python -m pytest -q --basetemp "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/data/processed/phase6-${verification_tag}-tmp" -o "cache_dir=D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/data/processed/phase6-${verification_tag}-cache"
```

Never reuse a user-data directory for pytest `--basetemp`: pytest manages that
directory. Both timestamped generated paths above stay within ignored output;
the executed final run used the same absolute-path pattern with the suffix
`20261102b`. A relative pytest cache path on this host was not sufficient.
Tests use small clearly synthetic fixtures; ordinary tests do not train the full
benchmark. Real MySQL tests use savepoints/owned records, not a database reset.

Stop safely: wait for ML completion, Ctrl+C in the Celery terminal for a warm
shutdown, then Ctrl+C in React, Express and FastAPI. Finally:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

This retains named data volumes. Never use the volume-removal option. Restarting
FastAPI or the worker must reuse the same database/artifact directories; saved
runs are persisted independently of browser memory.

## Limitations and next phase

These models estimate **observed sales**, not latent demand. Stockouts, closures,
missed exports and true zero demand are not distinguishable from missing
operational context. Public family-level benchmark results do not transfer as
SKU/store accuracy guarantees. The four-series/210-day bounded preset is for
reproducible development, with no hyperparameter tuning or production promotion.
Current prices, promotions, future stock and as-of categories are deliberately
excluded. Unknown days stay unknown; intermittent and sparse products can remain
baseline-only or insufficient.

No model is activated. No next-seven-day operational forecast, forecast table,
reorder recommendation, purchase order, POS deduction, barcode checkout,
websocket, multi-tenant hosting, RAG, cloud deployment or scheduler was added.
Recommended next is a separately reviewed Phase 7 contract for sufficiently
evaluated store-specific forecasts and conservative reorder recommendations,
with explicit activation, provenance and stock/supplier assumptions. It has not
been implemented here.
