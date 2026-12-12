# Phase 7: reviewed store forecasting and conservative coverage review

Implementation began 2026-11-02; this report was updated 2026-11-03
(Asia/Karachi). This phase extends the existing application without starting
Phase 8, creating purchase orders, changing stock or modifying imported sales.

## Verification status

**Phase 7 is complete and verified.** Automated regressions, genuine
HTTP/Redis/Celery/MySQL serving, restart persistence and preservation checks
passed. Browser visual verification was unavailable. Repository-wide frontend
lint reports fifteen pre-existing errors in unchanged files; targeted Phase 7
lint passed. Those limitations are detailed below.

Executed verification:

- Full backend regression: **878 passed, zero skipped**, 745.71 seconds, with
  one existing Starlette/httpx deprecation warning. This includes all 682 prior
  cases plus 196 Phase 7 tests. All changed-backend Ruff checks passed.
- Pure release/refit/inference and Decimal/FEFO coverage tests:
  **110 passed**, one existing Starlette/httpx deprecation warning, 19.62 seconds.
  This includes deliberate safe rejection of checksum-valid malformed native
  JSON as well as checksum/path/schema tampering.
- True separate-transaction MySQL concurrency tests:
  **6 passed**, the same existing warning, 11.57 seconds.
- Backend serving API/worker targeted run: **80 passed**, 72.41 seconds;
  Phase 6 job targeted regression **75 passed**, 87.96 seconds. These cases
  also appear in the full 878-case regression above.
- Final frontend regression: **289 passed**, zero skipped, thirteen files,
  202.64 seconds using `npm test -- --maxWorkers=1`. All 236 prior cases remain;
  53 new cases cover workflows and explicit assumption validation. The final
  production build passed, 2,888 modules in 1.61 seconds, without warnings;
  targeted ESLint passed for the changed forecasting/session/cache integration
  source and test paths. No frontend
  edits followed these final checks.
- Node integration regression: **8 passed**; its source is unchanged.
- Ruff passed for the pure serving module, its tests and concurrency tests.
- Repository-wide `npm run lint` was also executed and **fails with fifteen
  pre-existing errors** in unchanged files: `api/health.js` (five caught-error
  rules), `ProtectedRoute.jsx` (one refresh/export rule), auth validation (two
  control-regex rules), `InventoryProductPicker.jsx` (one refresh/export rule),
  `InventoryShared.jsx` (four refresh/export rules), `LoginPage.jsx` (one refs
  rule), and `ReceiveStockPage.jsx` (one useless-assignment rule). Their baseline
  hashes are unchanged. Phase 7 targeted ESLint passed; unrelated baseline
  source was preserved. Full-repository lint is not reported as passing.
- Alembic `current` is **20261102_02** and `check` passed with no new upgrade
  operations. Compose `config --quiet` passed; both MySQL/Redis containers are
  healthy and the original named-volume creation timestamps are unchanged.
- Direct service checks passed for FastAPI, MySQL, Redis and Node; all four
  corresponding requests through the real frontend proxy on 55173 returned
  HTTP 200, including checks with actual Origin55173 after restart. Node uses
  an explicit runtime CORS override; source/private environment files were
  unchanged. These HTTP checks are separate from visual browser verification.
- Actual computer-use inventory returned no apps or browsers, with native pipe
  unavailable (OS error 2) and browser-access host unavailable. A rendered
  browser click-through could not run. Component/build and real proxy checks
  passed; no visual walkthrough is claimed.
- A read-only SHA-256 preservation comparison checked all **210 baseline
  files**: zero missing, exactly the **21 documented intentional modifications**,
  and **189 unchanged**. Private environments, dependency manifests/lockfiles,
  original applied migrations, Node files and existing public benchmark
  artifacts matched their saved hashes. A fresh archive check matched
  **22,416,355 bytes**, SHA-256
  `12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
- Final live verifier: **exit 0**, eight workflow checks passed, including
  actual API/worker restart readback, immutable replay and guarded cleanup.
  Final preservation matched counts, row hashes and original column names for
  **all nineteen original application tables**. All five new serving tables
  are empty after synthetic cleanup. The original store remains INELIGIBLE
  with no active release; public versions 7/9 remain historical/inactive.
  There are **25 new source/documentation files** and **21 intentional
  modifications**; no dependency was installed or updated.

The concurrency suite uses genuine MySQL sessions and committed UUID-owned
stores. It replaces only source/inference computation with deterministic
boundaries to isolate transaction races. Native refitting, queue execution and
HTTP/restart persistence passed in the separate live verifier below. These
synthetic tests demonstrate behavior, not accuracy for a real grocery store.

The initial live attempt safely refused release before queueing because strict
equality rejected MySQL JSON's tiny numerical roundtrip differences. The fix
uses a tightly bounded numerical-copy matcher while keeping immutable artifact
metrics authoritative for selection and gates; dedicated tie/threshold tests
passed. Cleanup initially retained the synthetic fixture when ownership checks
could not complete; it was subsequently verified and cleaned with the guarded
procedure. The final live rerun, restart and preservation checks passed; actual
evidence is recorded below.

## Scope and architectural boundary

The delivered workflow is evaluated store version -> reviewed deployment
refit -> READY release -> separate explicit ADMIN activation -> seven dated
estimated observed-sales points per product -> optional read-only stock
coverage assessment. All new serving reads and writes require current-store
ADMIN membership. CASHIER receives 403. FastAPI owns all metadata and decisions;
Express remains an unchanged integration-only service.

Existing Phase 6 evaluation versions retain
`EXPERIMENTAL_NOT_ACTIVATED`. A backtest artifact was fitted at its historical
origin, so the application does not treat it as an already current full-history
deployment model. Favorita versions 7 and 9 remain public, historical,
family-level 2017 experiments. Their store/family identity is never converted
to a local SKU or activated as an operational store model. Historical backtest
views remain separate from the current-store forecast workspace.

The original local store has no authentic imported history. The final live
check confirmed INELIGIBLE with a null active model and a link to
`/app/imports/sales`.
No sample product, forecast, accuracy metric or reorder number is seeded into
the original store.

## Additive schema

New revision **`20261102_02`**, after `20261102_01`, creates five tables only:

- `ml_model_releases`: source version/run, owner/actor, candidate, horizon,
  cutoff/as-of, source/catalog fingerprints, immutable artifact reference/hash,
  reviewed policy/QA, intent key/hash, real task claim/heartbeat/stages, status
  and activation timestamps.
- `ml_model_activation_events`: own-store release/actor, ACTIVATE, DEACTIVATE
  or SUPERSEDE, administrator reason, replay key/hash and result snapshot.
- `ml_forecast_runs`: own-store release/actor, reviewed intent, seven-day
  literal dates, source/catalog lineage and immutable completed QA/product
  summary snapshot.
- `ml_forecast_points`: forecast/store/product/date with nonnegative
  Decimal(14,3) quantity and QA flags; one point per run/product/date.
- `ml_reorder_assessments`: own-store actor/product/forecast, request key/hash
  and immutable assumptions, stock, batch-allocation and refusal/result JSON.

Composite foreign keys enforce store ownership throughout. Unique keys fence
same-actor intent replay and one ACTIVE release per store/seven-day horizon.
Only COMPLETED seven-day forecast runs are inserted; there is no fabricated
background progress. Business timestamps persist as naive UTC; cutoff/output
dates have explicit store-local semantics. Reads are paginated, with page
1-1,000,000 and page size 1-100.

There are twenty-four mapped application tables plus `alembic_version` after
the migration. The original nineteen tables, applied migrations and old model
activation constraint are preserved. Upgrade refuses unexpected existing new
table names before MySQL DDL; downgrade refuses populated serving tables. No
`create_all()`, startup migration, table reset, truncation or volume removal is
part of the workflow. Alembic current/check verified the new head with no drift.

## Review, quality gates and release policy

Release admission checks an existing COMPLETED, own-store `store_history`
training run and its version/evaluation. It verifies the original artifact
manifest/model hashes, exact source fingerprint, owner, twenty-feature schema,
configuration, saved dependency versions and unchanged validation selection.
Recorded comparisons must cover all seven genuine labels for every product at
two validation origins and the later test origin. Metrics are checked against
those recorded comparisons; release does not re-run or re-score the old test.
MySQL JSON numerical copies may differ by tiny double-rendering roundtrips, so
only finite numerical leaves permit relative/absolute tolerance `1e-12` during
copy verification. Keys, list ordering, strings, booleans and nulls remain exact.
The immutable artifact's original metrics remain authoritative for selection
and quality gates: the tolerance cannot reselect a close validation tie or
relax a gate at its threshold. Source/artifact file hashes stay byte-exact.

The winner remains the lowest pooled validation MAE candidate, with existing
simple-baseline tie ordering. Final-test scores never choose the candidate.
All three baseline comparisons remain available. Fixed review gates apply to
the selected candidate both pooled and per SKU on validation and test:

- WAPE <= **50%** by default.
- `abs(mean(predicted - actual)) / mean(actual) <= 0.25` by default.
- Zero-observed evaluation requires zero error and zero signed bias.
- Complete genuinely observed calendar history, no hidden missing labels,
  and the configured minimum history count, default **30 days**.
- Explicit ADMIN acknowledgement of accuracy, signed bias, per-product
  warnings and the possibility that stockouts suppress observed sales.

These are conservative development gates, not client accuracy guarantees.
The thresholds are operator configuration declared before review, not knobs
to tune until a final test passes. The private `.env` is preserved; optional
defaults are documented in `python/.env.example`:

```dotenv
ML_RELEASE_MAX_SOURCE_AGE_DAYS=1
ML_RELEASE_MAX_WAPE=50
ML_RELEASE_MAX_ABS_BIAS_RATIO=0.25
```

The history threshold reuses `ML_BASELINE_MIN_DAYS=30`; the existing
`ML_XGBOOST_MIN_DAYS=90` still governs Phase 6 evaluation eligibility. The
policy is snapshotted with the release request, and a changed policy while
queued is refused. Operational APIs additionally require store-local
yesterday as the complete cutoff even if the broad helper freshness limit is
configured above one day; no past-date forecast is relabelled as current.

## Deployment artifact and activation

If XGBoost won validation, the worker fits a **new** native CPU model on all
eligible observations through the declared cutoff using the already evaluated
configuration and frozen identity encoders. It uses 60 depth-3 estimators,
learning rate 0.08, squared-error objective, histogram trees, CPU, one thread,
seed 42, full row/column sampling and max bin 128. The exact Phase 6 feature
construction is reused. At least fourteen complete 28-day feature rows per
product are required for that refit.

If a baseline won, the deployment release uses its actual fixed source
snapshot and rule. This applies even when the Phase 6 experiment also retained
a losing XGBoost artifact. Baseline releases have no fake `model.json`:

- `last_observed`: the last observed target is held fixed.
- `moving_average_7`: the mean of the seven observed dates ending at cutoff
  is held fixed for the horizon.
- `seasonal_naive_7`: the matching prior-week observed date supplies each
  of the seven future values.

New deployment files live under the configured ignored artifact root:

```text
releases/stores/<store_id>/<release_id>/
  manifest.json
  source.json
  model.json        # selected XGBoost only
```

This namespace is distinct from Phase 6 `stores/<store_id>/<training_run_id>`
and `favorita/<training_run_id>` evaluation directories. A manifest records
source/run/version identity, normalized observed-source snapshot/hash, selected
candidate, schema/code/dependency versions, exact features/encoders, config,
cutoff, as-of, fit-row counts and reviewed QA. Raw source provenance remains
linked by the existing exact source-row fingerprint. Publication reserves the
release intent and atomically renames a completed temporary directory without
overwriting an existing release. Checksums, strict relative paths, owned
namespace, symbolic-link rejection and native JSON loading prevent arbitrary
model paths or pickle/Joblib execution.

The real Celery task `smartstock.ml.release_model` runs on `smartstock_ml`.
Durable states are QUEUED -> REFITTING -> READY, or FAILED. Shared MySQL CPU
admission fences Phase 6 experiments against refits across API processes;
worker execution holds the existing ML named lock. Claim tokens, heartbeat,
current ADMIN membership and current source/catalog rechecks fence duplicate
delivery and changed data. Extraction uses a read-only MySQL transaction;
final READY registration rechecks lineage under current locks. Stale recovery
is explicit, requires an expired lease and an unowned execution lock, and
never retrains automatically.

READY does not imply ACTIVE. An administrator must separately review the
release and reason before activation. Store-row locking, a unique nullable
active horizon and activation audit events maintain one ACTIVE release for
the store/horizon. Replacing it marks the old release INACTIVE and records
SUPERSEDE. Deactivation preserves files, past forecasts and audit history.
An older INACTIVE release may be explicitly reactivated only while its exact
source/catalog/cutoff remain eligible; stale releases are refused. A failure
after file publication can leave an unregistered inactive artifact for
operator inspection; it cannot activate itself.

## Freshness, complete-day evidence and literal dates

The request's offset-aware `as_of` cannot be in the future and must be no more
than fifteen minutes old. Its store-local day is calculated with the existing
store timezone. ADMIN explicitly attests `fully_observed_through` as a complete
sales export. It must equal store-local yesterday. Source history must end
exactly there: later partial labels or a missing cutoff are refused.

Every active catalog product must have sufficient contiguous observed dates
through that shared cutoff. Existing history for inactive/unmatched products
also blocks a silent subset. No unknown date is filled with zero. Because
the Phase 5 transaction importer requires positive quantity and there is no
separate confirmed daily-coverage calendar yet, a genuinely zero-sale date
cannot currently be expressed as a complete zero observation. Intermittent
products can therefore remain ineligible; attestation does not erase that
limitation. A future complete-day evidence model needs its own reviewed design.

The seven forecast dates are `cutoff + 1` through `cutoff + 7`. For a current
yesterday cutoff the first date is **today**, not automatically tomorrow.
Results preserve literal dates and never move when reopened later. An aged
cutoff, new/changed imported history, new/changed active catalog identity or
unknown encoder identity makes the release stale or incompatible. Inventory
receipts, disposal and price changes do not independently invalidate the
catalog identity fingerprint; they affect new coverage assessments instead.
Source provenance still includes the established SKU/category identity fields.

Only **7 days** are implemented. Horizons **14/30 return 422** and appear as
disabled future options until independently validated multi-step backtests
exist. GET requests never quietly retrain or generate predictions.

## Exact features and recursive inference

The twenty ordered Phase 6 features remain:

```text
weekday, month, year, day_of_month, weekend, month_start, month_end,
series_code, entity_code, group_code,
lag_1, lag_7, lag_14, lag_28,
mean_7, std_7, mean_14, std_14, mean_28, std_28
```

Calendar fields come from each output date. Identity encoders retain their
evaluated ordering; unknown, missing or remapped codes are explicitly refused
rather than mapped to -1. Rolling standard deviation uses population ddof=0.
At step two onward the history dictionary contains earlier predictions for
future dates, never hidden future actual outcomes. Pure tests compare the
same Phase 6 feature function at days two and seven and prove later lag/mean
updates use prior predictions.

Bounded synchronous serving supports at most 100 product series x seven
steps, with native CPU threading fixed at one. It re-verifies source and
release bytes, clips predictions nonnegative, rejects NaN/infinity/overflow,
and rounds half-up to three decimal places at the API/persistence boundary.
Fractional kg/litre units remain fractional; no whole-piece rounding is
assumed. Decimal(14,3) points, source/catalog fingerprints and selected release
commit atomically with an immutable COMPLETED run. ML computations use the
existing float64 transformations; exact business quantities remain Decimal
outside ML, so binary ML rounding is an explicit numerical limitation.

These estimates describe **observed sales**, not unconstrained consumer demand,
revenue or profit. There is no calibrated confidence interval. Historical
per-SKU error and signed bias are displayed; public benchmark accuracy is never
reused as a guarantee for local products.

## Conservative coverage formula and refusal states

ADMIN selects a saved forecast/product and supplies lead time, review period,
safety quantity, unit increment and explicit conservative full-day planning
acknowledgement. Blank values remain UNKNOWN. Lead time is 0-7 whole days;
review period is 1-7. Their sum must fit all requested forecast dates and cannot
exceed seven. Safety is nonnegative Decimal(14,3); the explicit unit increment
is positive Decimal with up to three places. No supplier association, lead
time, MOQ, future delivery, order or inbound stock is inferred.

The existing inventory service supplies initialization, physical on-hand,
sellable and expired quantities. An uninitialized balance is not known zero.
The assessment snapshots the real owned batches and simulates FEFO allocation
through each forecast day. Expired stock is excluded; stock remains sellable
on its expiry date, matching existing inventory policy, then unused residue
expires before the next day. Each demand is consumed only once. The safety
reserve is assessed at the end of the selected window.

```text
U = sum of each day's unmet projected observed-sales quantity
R = sellable stock remaining after expiry-aware allocation at window end
S = explicitly entered safety quantity
Q = explicitly entered positive unit increment

coverage_gap = U + max(0, S - R)
suggested_quantity = ceil(coverage_gap / Q) * Q
```

This avoids subtracting stock twice or adding safety on every day. Exact
Decimal arithmetic and upward unit-step rounding preserve fractional units.
Unknown inbound supply is excluded. Full first-day estimates are treated as
remaining planning need only after explicit acknowledgement; the application
does not invent intraday proration. The gross quantity does not establish an
arrival schedule or guarantee early shortages can be avoided.

`PROVISIONAL_MANUAL_REVIEW` is returned only with all prerequisites. Otherwise:

- `UNINITIALIZED_STOCK`: no known physical balance; quantity remains null.
- `STALE_FORECAST`: inactive/stale source or output dates no longer begin on
  current store-local day; quantity remains null.
- `INSUFFICIENT_INPUTS`: missing lead time, review period, safety, unit step
  or full-day acknowledgement; reasons name each absent input.
- Coverage beyond seven days or missing forecast dates is rejected.
- Expiring supply produces a visible `SUPPLY_EXPIRING` warning and a real
  projected expiry loss in the daily allocation.

Assessments save immutable assumptions, stock/batch snapshots, dated allocation
and warnings. A later receipt/disposal needs a new assessment and leaves old
forecast outputs intact. No purchase order, supplier submission, receipt,
adjustment, movement, sales line or product-price write occurs.

## API and React workflow

The [HTTP contract](api/README.md#phase-7-reviewed-store-releases-and-seven-day-forecasts)
contains exact request/response fields, role/status policy and examples.
New operations are:

```text
GET  /api/ml/models/active
POST /api/ml/models/{version_id}/release
GET  /api/ml/releases
POST /api/ml/releases/recover-stale
GET  /api/ml/releases/{release_id}
POST /api/ml/releases/{release_id}/activate
POST /api/ml/releases/{release_id}/deactivate
GET  /api/forecasts/eligibility
POST /api/forecasts/generate
GET  /api/forecasts
GET  /api/forecasts/{forecast_id}
GET  /api/forecasts/{forecast_id}/points
GET  /api/reorder/assessments
POST /api/reorder/assessments
GET  /api/reorder/assessments/{assessment_id}
```

All model/forecast/assessment intents use a stable actor/store request key and
immutable intent hash. The explicit stale-release recovery POST has no body
or request key; its guarded lease checks are a separate manual operation.
Identical retries return the existing result with 200; changed payload under
the same key returns 409. New releases return 202, new forecasts/assessments
201. Authorization is checked before replay. Activation replay returns the
recorded audit result without reapplying a later superseded action. Missing or
foreign IDs return 404 and cashier attempts 403. Static active/readiness routes
precede dynamic IDs. No raw filesystem paths, JWTs, credentials or tracebacks
are part of new serving responses.

React JavaScript routes `/app/forecasts`, `/app/forecasts/:forecastId` and
`/app/reorder` extend the existing protected admin application. `/app/ml/models`
shows original inactive versions separately from reviewed deployment releases,
including baseline comparison, per-product validation/test error and bias,
cutoff, source lineage and explicit activation/deactivation. The forecast page
uses real readiness/empty/error/loading states, seven saved dates and a chart
with an accessible quantity table. Live stock is fetched from inventory;
saved forecasts remain immutable. Coverage review displays assumptions,
physical/sellable/expiry quantities, refusal reasons and manual-review warnings.
There is no Place Order action.

The existing Axios client, React Query, Zustand session scope, Recharts and
design components are reused. Uncertain transport/5xx responses keep the exact
reviewed target/body/key in memory; definite rejection clears that intent for
new review. Logout/store/session changes clear private intents and caches.
Catalog/import/stock changes invalidate affected current views without
rewriting saved snapshots. No TypeScript, new framework or dependency is added.

## File inventory

New backend and verification files:

```text
python/alembic/versions/20261102_02_reviewed_forecast_serving.py
python/app/api/routes/serving.py
python/app/core/ml_admission.py
python/app/ml/serving.py
python/app/models/serving.py
python/app/schemas/serving.py
python/app/services/serving.py
python/app/workers/release_tasks.py
python/scripts/verify_forecast_flow.py
python/tests/test_forecasts.py
python/tests/test_forecast_concurrency.py
python/tests/test_serving.py
docs/phase-7.md
```

Modified backend files:

```text
python/app/core/config.py
python/app/main.py
python/app/models/__init__.py
python/app/workers/celery_app.py
python/app/services/ml.py
python/.env.example
python/tests/test_schema.py
```

The Phase 6 service change adds only shared CPU admission/checking; the schema
test adds the five expected tables. Existing applied migrations and Phase 6
feature/data/pipeline implementations are not replaced. The final preservation
comparison verified protected files and all original table rows.

New frontend files:

```text
frontend/src/api/forecasts.js
frontend/src/store/useForecastIntents.js
frontend/src/pages/ForecastsPage.jsx
frontend/src/pages/ForecastDetailPage.jsx
frontend/src/pages/ReorderPage.jsx
frontend/src/features/forecasts/ForecastReadiness.jsx
frontend/src/features/forecasts/ForecastShared.jsx
frontend/src/features/forecasts/ModelReleases.jsx
frontend/src/features/forecasts/useForecastWrite.js
frontend/src/features/forecasts/validation.js
frontend/src/features/forecasts/validation.test.js
frontend/src/features/forecasts/ForecastFlow.test.jsx
```

Modified frontend files:

```text
frontend/README.md
frontend/src/routes/AppRoutes.jsx
frontend/src/layouts/AuthenticatedLayout.jsx
frontend/src/features/imports/useImportWrite.js
frontend/src/features/inventory/useInventoryWrite.js
frontend/src/features/catalog/useCatalogWrite.js
frontend/src/features/auth/SessionBoundary.jsx
frontend/src/features/ml/MlShared.jsx
frontend/src/features/ml/MlFlow.test.jsx
frontend/src/pages/MlModelsPage.jsx
frontend/src/pages/MlPage.jsx
```

The existing ML test retains its prior assertions and adds empty active/release
responses for the additional reads. Root `README.md`, `docs/api/README.md` and
`docs/architecture/README.md` are updated. No dependency installation, lockfile
replacement, private-environment edit, dataset move or volume recreation is
required. Final file/archive and database-row preservation checks passed as
recorded above.

## Reproducible Windows Git Bash commands

Reuse already-running project processes and healthy containers. Check ownership
and free ports before starting a missing service; do not spawn duplicates or
stop unrelated listeners. This host reserves port 5173, so React uses an
explicit 55173 override. Existing private environment files remain authoritative.

Infrastructure and migration, from the repository:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps
cd python
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
```

Separate existing VS Code/Git Bash terminals:

```bash
# FastAPI
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

```bash
# One real CPU worker for experiments and release refits
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

```bash
# Integration service
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173,http://localhost:55173,http://127.0.0.1:55173" npm run dev
```

```bash
# React on this Windows host
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
FRONTEND_PORT=55173 npm run dev
```

The integration-service command explicitly extends its allowed local origins
to 55173 while preserving the two default 5173 origins. Its private `.env` and
source remain unchanged. A request without `Origin` can succeed while a real
browser Origin is rejected by the existing strict Express CORS policy, so the
origin-bearing health check below is required on this host. An already-running
Node process must be restarted deliberately with that environment override
before it takes effect; do not spawn a second listener.

Actual direct/proxy checks:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/check_services.py
curl --fail http://127.0.0.1:55173/api/health
curl --fail http://127.0.0.1:55173/api/health/database
curl --fail http://127.0.0.1:55173/api/health/redis
curl --fail http://127.0.0.1:55173/integrations/health
curl --fail -H 'Origin: http://localhost:55173' http://127.0.0.1:55173/integrations/health
```

Full tests/build, using fresh absolute project-local temporary/cache paths if
Windows temp permissions require them:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
PHASE7_STAMP=$(date +%Y%m%d-%H%M%S)
PHASE7_ROOT="$(cd .. && pwd -W)"
python -m pytest -q --basetemp="$PHASE7_ROOT/data/processed/phase7-pytest-temp-$PHASE7_STAMP" -o "cache_dir=$PHASE7_ROOT/data/processed/phase7-pytest-cache-$PHASE7_STAMP"
python -m ruff check app/ml/serving.py app/services/serving.py app/workers/release_tasks.py tests/test_serving.py tests/test_forecasts.py tests/test_forecast_concurrency.py
cd ../frontend
npm test -- --maxWorkers=1
npm run build
# Repository-wide lint currently reports the documented 15 unchanged errors.
npm run lint
# Phase 7 source/test lint, reusing the installed ESLint package:
npx --no-install eslint src/api/forecasts.js src/store/useForecastIntents.js src/features/forecasts src/pages/ForecastsPage.jsx src/pages/ForecastDetailPage.jsx src/pages/ReorderPage.jsx src/routes/AppRoutes.jsx src/layouts/AuthenticatedLayout.jsx src/features/imports/useImportWrite.js src/features/inventory/useInventoryWrite.js src/features/catalog/useCatalogWrite.js src/features/auth/SessionBoundary.jsx src/features/ml/MlShared.jsx src/features/ml/MlFlow.test.jsx src/pages/MlModelsPage.jsx src/pages/MlPage.jsx
cd ../nodejs
npm test
```

Use a newly generated path each time; pytest owns only that generated test
directory, never a user-data directory. The normal `python -m pytest -q` also
works on hosts with usable system temp/cache permissions. The `PHASE7_ROOT` variable
above is task-local and does not replace a system environment variable.

Live native/worker/proxy verification:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/verify_forecast_flow.py --frontend-url http://127.0.0.1:55173 --pause-for-restart
```

This development-only verifier generates credentials in memory, creates an
explicit UUID-owned SYNTHETIC store, imports 140 contiguous days for two
products through the real import API, runs real Phase 6 training and a Phase 7
Celery refit, activates explicitly, checks fourteen points/seven dates and
real expiring inventory, and compares all nineteen prior table hashes. At
`RESTART_READY`, restart only this project's FastAPI and worker processes in
their terminals, then press Enter in the verifier. It checks persisted
forecast/point/assessment identity and replay. Guarded cleanup removes only
captured synthetic rows and manifest-verified private artifact directories;
uncertain/nonterminal fixtures are retained for review. Evidence JSON is saved
under ignored `data/processed/phase7-live-evidence-<nonce>.json`. The final
executed result and preservation evidence follow.

Stop only after running jobs finish: Ctrl+C once for a warm Celery shutdown,
then React, Express and FastAPI. From the root:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

This preserves named volumes. Never use the volume-removal flag. No Celery Beat,
cron, automatic retraining or automatic purchasing is configured.

## Executed live serving and preservation evidence

The final verifier exited 0. Evidence is retained locally at
`data/processed/phase7-live-evidence-93cc75756d5e46b596a5045b88914c00.json`;
the separate final preservation result is
`data/processed/phase7-final-preservation.json`. These ignored evidence files
contain verification results, not passwords or JWTs.

The explicitly SYNTHETIC isolated store imported **280 real API-staged sale
lines**, two products over **140 contiguous dates, 2026-06-16 through
2026-11-02**. Genuine Phase 6 Redis/Celery training run **312**, temporary model
version **137**, selected **XGBoost by validation MAE**. No winner was forced.
The two validation origins were October 12 and 19; the final test origin was
October 26, with seven-day output windows ending October 19, October 26 and
November 2 respectively. All series/origin label coverage was complete.

Actual synthetic validation comparisons:

- Last observed: MAE 14.000000, WAPE 64.739884%, signed bias +6.000000.
- Moving average seven: MAE 14.000000, WAPE 64.739884%, signed bias 0.000000.
- Seasonal naive seven: MAE 14.000000, WAPE 64.739884%, signed bias 0.000000.
- Selected XGBoost: MAE **1.164127**, RMSE **2.055409**, WAPE **5.383245%**,
  signed bias **-1.095176** over 28 validation labels.

Actual synthetic final-test comparisons:

- Last observed: MAE 8.000000, WAPE 27.947598%, signed bias -8.000000.
- Moving average seven: MAE 14.000000, WAPE 48.908297%, signed bias -14.000000.
- Seasonal naive seven: MAE 14.000000, WAPE 48.908297%, signed bias -14.000000.
- Selected XGBoost: MAE **2.202944**, RMSE **2.883366**, WAPE **7.695873%**,
  signed bias **-2.201737** over 14 test labels.

Per-product selected-model test evidence remained visible: the first synthetic
SKU had MAE 1.449946, WAPE 5.770930%, bias -1.447533; the second had MAE
2.955941, WAPE 9.201373%, bias -2.955941. Both passed the predeclared per-SKU
gates. These are controlled synthetic code-verification results, **not measured
accuracy for the original store**.

A genuine release task created deployment release **145**, READY at cutoff
**2026-11-02**, refitting **224 feature rows, 112 per product**, through all
allowed history. Its new native SHA-256 was
`1a1989c487570cd51a598928ed3e1463d4948fc7ffecb33ce35b08fb2b553de8`,
different from the historical evaluation-fit model
`df0c45a040737036f4824d3de811b4cb095a2c2ecf568944ac50ae5897eb6c3e`.
The release manifest SHA-256 was
`d78099edd086eead11e362613017a2588a0397d07a63c375ab05a1c40def6f0c`.
Separate native/baseline tests genuinely exercised all three baseline winners,
including a baseline winning over an available evaluated XGBoost artifact;
no fake native file was published for those baseline releases.

Explicit ACTIVATE/replay, DEACTIVATE and reviewed reactivation were verified.
Forecast **30** persisted **14 Decimal points over seven actual dates,
2026-11-03 through 2026-11-09**. Identical intent replay returned that result;
conflicting keys/payloads and unsupported 14/30 days were refused. CASHIER
serving reads/writes returned 403 and foreign-store IDs returned 404.

Actual receiving created 80.000 units expiring on the first date and 20.000
stable units for one synthetic product; the other remained uninitialized.
Missing assumptions produced a null quantity/INSUFFICIENT_INPUTS, and unknown
stock a null quantity/UNINITIALIZED_STOCK. With explicit two-day lead,
three-day review, 1.250 safety and 0.125 unit step, five-day projected sales
were **46.272**, expiry loss **74.637**, gross gap **22.159**, and the
provisional manual-review quantity **22.250**. Physical stock stayed exactly
**100.000**, with no forecast/assessment stock writes.

The verifier paused for an actual project FastAPI/Celery restart and then
confirmed identical forecast, point, assessment and request-replay responses.
Original nineteen-table snapshots matched during all Phase 7 serving actions.
Guarded cleanup removed only the captured synthetic store/users/rows and
manifest-verified private artifacts. The temporary run/version/release/forecast
IDs above are evidence references, not retained operational models or demo
forecasts in the original store.

Final preservation then rechecked the pre-Phase-7 baseline: all nineteen table
row counts/hashes and original column names matched; all 210 protected files
existed, 189 were unchanged and exactly 21 were intended modifications; the
archive bytes/hash matched; all five new serving tables had zero retained rows.
Existing credentials, original accounts, volumes and public model versions 7/9
were preserved. The original store remained empty, INELIGIBLE and inactive.

## Limitations and recommended Phase 8

- Current empty-store eligibility and public model protection must remain
  truthful; synthetic verification does not establish real-store accuracy.
- Confirmed daily coverage is an administrator attestation plus strict observed
  continuity, not a POS close-of-day ledger. Zero-sale/missing-day distinction
  needs later source evidence. Missing stockout labels can understate demand.
- Pooled and per-SKU signed errors can remain substantial inside fixed gates;
  there are no calibrated intervals, causal demand claims or purchasing promises.
- The one-thread Windows solo worker is a development setup with cooperative
  lease/deadline checks, not a production hard-kill worker architecture.
- Native dependency/schema incompatibility requires explicit reevaluation;
  stale history/catalog requires explicit retraining and release, never GET
  side effects. Old snapshots remain immutable.
- Browser visual verification was unavailable. Component, build, real HTTP,
  worker, restart and preservation checks passed independently; they do not
  constitute a rendered browser walkthrough.
- Repository-wide frontend lint has the fifteen documented pre-existing errors
  in unchanged files. Targeted Phase 7 lint passed; those unrelated files were
  not modified to conceal the limitation.

Recommended Phase 8 is store-scoped POS sales with stable transaction
idempotency, atomic FEFO deductions, barcode workflow, audited sale reversal
and a clear imported-history/POS deduplication boundary. Complete-day evidence
and stockout context should be designed alongside those genuine sales events.
No Phase 8 implementation has been started.
