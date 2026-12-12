# Phase 10: reviewed observed-sales evaluation

Implementation resumed 2026-11-10, Asia/Karachi; the immutable preflight snapshot
was captured on 2026-11-08. This phase extends the existing repository only.

**Verification status: VERIFIED — 16 November 2026.**
Report updated **2026-11-16, Asia/Karachi**. The final 16 November backend run
passed **1,264 tests**; a fresh normal frontend repeat passed **499 tests**.
Three exact concurrent-assessment probes passed on **12 November**, and the
complete real Celery/restart live verifier passed on **16 November**.
A fresh 16 November check confirms all **45 tables and schemas** and protected
file hashes still match the recovery baseline. Both final post-live complete
regressions, preservation and documentation checks passed. The required signoff
gates are complete; the 15 existing repository lint errors remain documented below.
See [current recovery evidence](#recovery-verification-on-16-november-2026).
The detailed 11 November results below remain historical evidence. Pending
markers were removed after every required check passed. Phase 11 is not implemented.

## Boundary and data flow

The explicit new origin is **`reviewed_sales`**, labelled **QUALITY-REVIEWED
OBSERVED SALES**. It fits the existing 16-character origin columns. The legacy
`store_history` extraction function is preserved byte-for-byte; public Favorita
remains an independent family-level benchmark. Phase 9 snapshots retain their
31-day limits, original immutable contents and `training_connected:false`.

```mermaid
flowchart TD
    Sources[Native imports and gross completed POS facts] --> Quality[Phase 9 sources, overlap decisions and day evidence]
    Quality --> Assemble[Explicit bounded 31-day window assembly]
    Scope[ADMIN-selected range, products, sources and unit evidence] --> Assemble
    Assemble --> Manifest[Immutable manifest, exact cells, block hashes and lineage]
    Manifest --> Approval[Separate ADMIN approval with reason and acknowledgement]
    Approval --> Request[Separate confirmed existing training-runs request]
    Request --> Queue[MySQL admission and existing Redis/Celery queue]
    Queue --> Worker[Current approval, authorization and provenance revalidation]
    Worker --> Evaluation[Existing 20-feature, three-origin baseline/XGBoost evaluation]
    Evaluation --> Inactive[Immutable inactive experimental model and metrics]
    Inactive --> Refusal[REVIEWED_RELEASE_UNSUPPORTED]
```

FastAPI owns all decisions and persistence. Node remains integration-only.
Nothing automatically approves coverage, resolves a duplicate, creates labels,
requests training, activates a release, generates a forecast or modifies stock.

## Explicitly blocked release path

This phase implements the prompt's permitted **evaluated-adapter-only fallback**.
The existing Phase 7 refit, release artifact, frozen inference source and encoder
validation require `store_history` throughout. They also require the full eligible
active catalog through local yesterday, rather than an arbitrary reviewed subset.
Extending only the origin check would bypass those provenance guarantees.

Reviewed models therefore return `release_support.supported:false` and
`REVIEWED_RELEASE_UNSUPPORTED`. A direct release request is refused before any
release mutation. The UI distinguishes this from a public benchmark. Existing
legacy release, separate READY/ACTIVATE decisions, immutable seven literal dates,
FEFO assessments and 14/30-day refusals retain their existing behavior.

## Preflight and preservation baseline

There is no `.git` metadata in this workspace or project, so a Git working-tree
diff cannot identify earlier unrelated edits. The current state was captured
before changing application files; no prior work was reset or overwritten.
`python/README.md` was absent; Phase 10 supplies it rather than assuming contents.

`data/processed/phase10-preservation-baseline.json` records **295 file hashes**,
all **38 existing tables' row counts/hashes/original columns**, physical schema,
head `20261108_01`, the legacy extraction function hash and original archive hash.
The current owner data includes 11 products, seven categories, five suppliers,
100 historical sales, six imports, two POS sales, two returns, two batches,
five movements, three users and three memberships. TEST/DEMO owner rows are data.
No private environment values, credentials, password hashes or owner rows are
printed in evidence or documentation.

Both existing named volumes retain creation timestamp `2026-10-30T17:46:03Z`;
identities are recorded in `data/processed/phase10-infrastructure-baseline.json`.
MySQL/Redis were reused healthy on loopback 23306/6379. App ports were free;
temporary servers were started only after bind checks and exact process records.
Their identities were rechecked on resume before the owned API restart.

## Reviewed additive schema

Revision **`20261110_01`**, after `20261108_01`, adds seven tables:

- `ml_reviewed_datasets`: immutable selection/core manifest/hash and audited
  assessment/approval state, timezone, range, current audit version.
- `ml_reviewed_dataset_sources`: same-store registry references and frozen policy.
- `ml_reviewed_dataset_products`: same-store products, declared SKU/unit and
  external historical identity/unit evidence reference.
- `ml_reviewed_dataset_blocks`: ordered immutable <=31-day cells and native
  lineage, per-block hashes and source/policy/coverage fingerprints.
- `ml_reviewed_dataset_events`: append-only ASSESS, APPROVE and TRAIN_SUBMIT
  evidence, actor, version, reason, timestamp and content checksum.
- `ml_reviewed_dataset_write_intents`: actor/store scoped immutable request digest
  and frozen result for safe retry across uncertain transport or restart.
- `ml_reviewed_dataset_training_links`: same-store native run, approved dataset
  hash, approving audit version and submitting actor.

Composite foreign keys enforce store/product/source/run/actor membership identity;
restrictive deletes preserve lineage. The only existing-table changes extend
`ck_ml_runs_dataset` and `ck_ml_models_dataset` to allow `reviewed_sales`.
No existing column or business value changes. There are **45 mapped application
tables plus `alembic_version`**; application startup performs no DDL.

Root reviewed static migration and offline SQL before applying it. Upgrade
refuses unexpected new tables, missing old checks or unexpected existing origins.
Downgrade refuses any populated new lineage/audit table or reviewed run/model,
including an orphaned reviewed origin. Applied migrations are frozen.
Reviewed SQL: `data/processed/phase10-reviewed-ddl.sql`.

## Exact scope, windows and target rules

Assessment declares a finite local range, one to twenty products and one to
twenty registered source IDs. Every selected product has an explicit current SKU,
unit and historical identity/unit evidence reference. Historic imported lines
retain normalized product/SKU identity but lack native unit snapshots; the
administrator's external unit evidence and separate approval acknowledgement
are required. Native POS SKU/unit snapshots must match. Identity changes stale
the dataset; current catalog membership never proves historical assortment.

The assembler tiles the complete horizon into exact ordered 31-day windows;
e.g. 140 days is 31+31+31+31+16. It preserves Phase 9's per-window limits and
requires exactly one cell for every declared date/product. Missing, duplicate,
overlapping or reordered windows/cells fail. No silent LIMIT truncation is used.
Each native fact appears at most once across cells. Each block and the core
manifest have independently recomputable canonical SHA256 checksums.

Bounds: **366 days, 20 selected products, 20 selected sources, 50,000 combined
source facts, 5,000 per window, 1,000 cells per window, 16 MiB full manifest**.
The inherited Phase 9 analysis scope also bounds current catalog/registry size
to 100 and candidate pairs per window to 1,000. Overflow refuses explicitly.
Detail/audit/lineage reads are bounded and paginated; blockers expose total and
truncation metadata with full cell evidence in the lineage pages.

Every training cell needs fresh VERIFIED_COMPLETE evidence for a prior open
store-local day. Retained positive native facts supply exact nonnegative gross
observed quantities. A zero additionally requires explicit historical product
applicability and no positive original facts. Policy exclusion never creates a
zero. Unknown, incomplete, stale, conflicted, closed, current or future days
block admission; no interpolation or forward fill occurs.

Only enabled VERIFIED_REAL non-test sources qualify. TEST, DEMO, UNVERIFIED and
benchmark namespaces cannot be overridden into training. Current registry policy
also independently gates displayed approval/training capabilities, including
an artificially engineered test approval. The owner's demonstration history
therefore remains honestly ineligible.

All possible same-product/day overlaps need review. Identical values never prove
a duplicate. Existing Phase 9 duplicate-connected-component, contradictory
keep/exclude, unresolved split/aggregate and import/import namespace refusals
are reused. Explicit source exclusions and every included/excluded native ID
remain visible. Gross units never silently blend unresolved source streams.

Returns stay independent quantities/refunds on their return event local date;
they do not alter sale-day labels or create negative training demand. Inventory
context remains UNKNOWN/PARTIAL and never supplies inferred opening stock,
all-day stockouts, lost demand or synthetic zero labels. Estimates concern
**observed sales**, not latent customer demand or guaranteed accuracy.

## Approval, transactions, freshness and worker execution

All reads/writes require current-store ADMIN; CASHIER receives 403, missing or
foreign resources 404, unauthenticated requests 401. Server identity comes from
current JWT membership, never a client actor/store field. Private responses,
including errors, use no-store. Errors contain safe codes and actionable text.

Audited writes capture primitive auth IDs, clear the auth read snapshot, lock
Store first and recheck active user/membership. They acquire bounded ordered
current product locks before consistent reads: older catalog edits lock products
without taking Store. This also fences SKU/unit changes without changing the
legacy catalog service. Only MySQL 1205/1213 retry, at most three whole attempts.
Failure rolls back the whole assessment/approval or run/link/audit/intent unit.

Assessment does not approve. APPROVE requires expected version/hash, reason,
external evidence reference and two explicit acknowledgements. Staleness requires
a new immutable assessment/approval; old evidence remains intact. TRAIN_SUBMIT
increments audit version but retains the exact approved APPROVE-event version.
No approval itself queues work.

The existing training endpoint accepts explicit `reviewed_sales` plus a reviewed
dataset ID/hash. Admission shares existing cross-process CPU serialization.
It commits run, native dataset link, submission event and frozen retry result
before Redis. Same key/body replays the original response; changed content 409.
Current authorization is rechecked even on replay. Queue acknowledgement failure
never automatically resends an uncertain task; inspect the original run through
GET, retain the original key/body and distinguish frozen POST from live status.

The worker never chooses a latest dataset. It pins dataset ID, manifest hash and
approved audit version. It validates native links, initial ASSESS/APPROVE audit,
block/junction integrity and full current source assembly before fitting,
immediately before artifact publication under Store/Product/Run locks, and
again before final model registration. Role loss, changed source/coverage/policy,
corruption or dependency mismatch fail safely. Artifact paths reject traversal,
symlinks/junctions and edited/missing files. Full reviewed provenance must match
the frozen run, not just three identifying fields.

Late facts or source/review/catalog changes inside the declared scope make it
stale; outside-range transactions cannot silently extend the dataset. A later
store-local cutoff needs a new scope and approval. Past model/evaluation evidence
is immutable and never retargeted to new arrivals.

## Existing evaluation and metric formulas

The unchanged ordered 20 features and lag/rolling rules feed the same CPU pipeline.
Decimal strings persist in manifests/cells; float64 conversion happens explicitly
at the model-feature boundary. Default minimums remain 30 observed days for
baselines, 90 for XGBoost; complete lag-28 fit rows and aligned splits still apply.
140 reviewed contiguous days is preferred, not a fabricated eligibility waiver.

For last date E, validation origins are E-21 and E-14, and final test origin E-7;
each predicts the next seven literal days. Training rows/features use only dates
<= origin; recursive later steps use predictions, never future actual labels.
Validation pooled MAE alone selects the candidate, with original simple-baseline
tie order; final test never chooses a winner. Baselines and CPU XGBoost use the
existing development preset, 60 trees, one thread and seed 42. No scheduler/GPU
install or threshold reduction was introduced.

MAE = mean(abs(predicted-actual)); RMSE = sqrt(mean(error squared));
WAPE = 100*sum(abs(error))/sum(abs(actual)), undefined when denominator is zero;
signed bias = mean(predicted-actual). Public/synthetic metrics never become owner
accuracy. Experimental models stay inactive; seven-day evaluation is not a release.

## API and operational guide

Six new operations under `/api/ml/reviewed-datasets`: GET list, POST `/assess`,
GET `/{id}`, POST `/{id}/approve`, GET `/{id}/lineage` and GET `/{id}/events`.
Full request/response/error examples are in [API contracts](api/README.md#phase-10-approved-reviewed-sales-datasets-and-evaluated-training).
Existing `POST /api/ml/training-runs` adds the explicit reviewed origin and ID;
the two legacy dataset chooser contracts and request hashes remain compatible.

ADMIN route `/app/data-quality/reviewed-datasets` and its `/:datasetId` detail
guide source/overlap review -> exact scope -> assessment -> immutable evidence
review -> separate approval -> separately confirmed evaluation -> existing metrics.
The original five Data Quality tabs remain, with an adjacent reviewed-dataset
link. The existing ML pages display origin and approved lineage distinctly.
Queries/intents are account/store/session scoped, cleared on role/store/logout
changes; delayed completions cannot populate a later session. Unknown write
outcomes freeze edits and preserve the same key/payload for explicit retry.

Use actual external evidence only. The engineering verifier's temporary synthetic
store and any controlled local harness do not establish genuine retail history
or owner model accuracy. Browser/manual checklist:

1. Sign in as ADMIN, confirm current store and inspect real source classifications.
2. Verify TEST/UNVERIFIED selection, partial days, closed dates and unresolved
   overlaps show blockers and disabled approval/training.
3. With genuinely qualifying history, explicitly choose dates/products/source
   policy and provide historical SKU/unit evidence. Inspect every window seam,
   null/zero distinction, retained/excluded fact, audit and evaluation window.
4. Confirm approval with reason/evidence, then separately confirm CPU evaluation.
   Inspect actual progress and metrics; no release action is available for this origin.
5. Reopen coverage or add a late fact; verify stale/refusal and retained older audit.
6. Confirm CASHIER/foreign-store denial, uncertain same-intent retry, logout/store
   switching and unchanged Products/Inventory/Imports/POS/ML/Forecast/Reorder pages.

## Exact Windows Git Bash commands

Reuse healthy services; do not create duplicate port listeners. Private `.env`
files are preserved. Run each application in its own terminal.

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps
cd python
source .venv/Scripts/activate
python -m alembic current
python -m alembic check
BACKEND_PORT=18000 python -m app
```

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
FASTAPI_PROXY_TARGET=http://127.0.0.1:18000 FRONTEND_PORT=55173 npm run dev
```

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173,http://localhost:55173,http://127.0.0.1:55173" npm run dev
```

For an explicitly requested eligible experiment or the opt-in live refusal
verification below, start the existing worker in its own terminal:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

Windows solo is a development workaround, not production execution. No Beat.
Tests/checks (always generate new project-owned pytest directories):

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
BACKEND_PORT=18000 FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
cd python
source .venv/Scripts/activate
P10_STAMP=$(date +%Y%m%d-%H%M%S)-$RANDOM
P10_ROOT="$(cd .. && pwd -W)"
python -m pytest -q -ra --durations=15 --basetemp="$P10_ROOT/data/processed/phase10-pytest-temp-$P10_STAMP" -o "cache_dir=$P10_ROOT/data/processed/phase10-pytest-cache-$P10_STAMP"
rg --files app tests alembic scripts -g '*.py' -g '!app/ml/artifacts/**' -0 | xargs -0 python -m ruff check
python scripts/verify_reviewed_dataset_flow.py --pause-for-restart --verify-celery-refusal
cd ../frontend
npm test -- --maxWorkers=1
npm run build
./node_modules/.bin/eslint src/api/ml.js src/api/reviewedDatasets.js src/routes/AppRoutes.jsx src/store/useReviewedDatasetIntents.js src/pages/{MlPage,MlRunsPage,MlModelsPage,ReviewedDatasetsPage}.jsx src/features/reviewed-datasets src/features/data-quality/DataQualityShared.jsx src/features/ml/MlShared.jsx src/features/forecasts/ModelReleases.jsx
npm run lint
cd ../nodejs
npm test
```

At RESTART_READY restart only the identified SmartStock API and wait for health,
then press Enter in the verifier. Credentials remain in memory; only captured
UUID fixture records and verified temporary artifact paths may be removed.
Run the live verifier only after pytest finishes, with the unpatched owned
worker ready, no existing project worker and no owner active/queued/unacknowledged
ML jobs. The flag publishes one explicitly synthetic refusal task; it does not
waive source eligibility or fit an operational model. It checks database status,
native policy and actual broker acknowledgement; there is no Celery result backend
or remote-control inspection. Do not remove Redis keys to satisfy this check.
Stop apps with Ctrl+C in their own terminals after any real experiment finishes.
From project root `docker compose down` stops infrastructure and retains volumes.
Never remove volumes or stop unrelated processes to free a port.

## Recovery verification on 16 November 2026

The previous recovery made application and fixture repairs, but stopped before
all verification and before updating this report. The original 11 November
failure logs remain valid historical evidence; they do not describe the latest
completed backend/frontend runs.

### Changes since the blocked report

- `python/app/ml/reviewed_data.py`: replaces repeated per-day SQL extraction
  with exact native-day projections from each bounded block and one coverage
  read per block. Store and ordered Product locks, both complete assemblies,
  canonical manifest equality, Decimal semantics and source policy remain.
- `python/scripts/verify_reviewed_dataset_flow.py`: selects overlap candidates
  by exact receipt, native sale and item identity. Cleanup acquires ordered
  owned Store locks and recaptures durable fixture IDs before the existing
  ownership checks and individual-ID deletes.
- `python/tests/test_imports.py`: registers fixture cleanup before setup writes
  and captures principal/catalog IDs before the single initial COMMIT. A lost
  acknowledgement is resolved through a fresh connection without retrying COMMIT.
- Added `python/tests/test_reviewed_batching.py` and
  `python/tests/test_reviewed_verifier.py`. The recovery adds **19 cases**:
  eight batching/lifecycle, nine verifier and two importer acknowledgement cases.
- `docs/phase-10.md`, root `README.md` and `frontend/README.md`: current
  recovery evidence, historical failures and consistent status links.

No frontend source, test assertion, timeout, private environment, dependency,
applied migration, original dataset or release policy was changed by recovery.

### Outcome of the reported issues

- **Concurrent assessment HTTP 503:** the measured N+1/Store-lock cause was
  fixed. Three isolated exact probes and the complete live verifier returned
  the required 201/200 pair with one audit/intent.
- **PyMySQL 2013 read timeouts:** the reproduced assessment trigger was fixed.
  Neither complete recovery backend run recorded an unexpected 2013/2006
  disconnect. The original non-assessment timeout causes were not individually
  proven; this is not a guarantee against every future connection loss.
- **Backend regression failures:** the fixture acknowledgement-loss cleanup
  defect was repaired; the latest complete run passed all 1,264 cases.
- **Three frontend failures:** they pass unchanged in complete recovery runs.
  Earlier timing failures remain documented; no frontend application code fix
  or assertion/deadline relaxation is claimed.
- **Reviewed dataset navigation:** both formerly failing training-navigation
  flows pass within the full 499-case regressions. A rendered browser
  walkthrough remains unperformed.

### Root cause and exact concurrent assessment

The baseline reproduction recorded MySQL/PyMySQL **2013** with nested
`TimeoutError` during **SELECT stores FOR UPDATE**, after **3,004.844 ms**.
The holder retained the Store lock for **8,585.963 ms**, executing **2,924 SQL
statements**; each of its two complete assemblies executed **1,447**.
Pool checkout took **0.009/0.011 ms**, so this reproduction did not show pool
starvation. Repeated native extraction under the required Store lock made the
waiter exceed the unchanged three-second driver read timeout.

After batching, three separate real 140-day/280-cell probes returned **201/200**,
committing one dataset audit and one intent. Changed content under the same key
was refused. Each holder executed **134 statements**, each assembly **52**;
Store hold times were **1,497.689 / 866.992 / 803.400 ms**. Waiter acquisition
took **1,497.578 / 870.588 / 806.599 ms**. Every probe cleaned only its captured
UUID fixtures and matched original table/protected-file hashes. Native sources
remained TEST. The three-second timeout was not increased.

Evidence under `data/processed/`:

- `phase10-recovery-assess-baseline.json`
- `phase10-recovery-task-a-metrics-20261112T092644Z-e0ef9fe5c04348eaaa9713a1115ef329.json`
- `phase10-live-evidence-a96a428ca4d64634bec06a98d9232fe1.json`
- `phase10-live-evidence-6aaf5b948004405099ebc8518e15c80f.json`
- `phase10-live-evidence-3678dfa1967e48e4be261aef721b0e93.json`

This fixes the measured timeout trigger. It does not establish that every
possible MySQL 2013 failure has been eliminated. Optional performance-schema
inspection had a separate **1142 permission denial**; no grants were changed.

### Recovery regression evidence before the complete live flow

- **12 November, complete backend:** **1,264 passed, zero failed/errors/skipped**,
  one existing warning, **848.75 seconds**, exit **0**. This includes all
  1,098 pre-Phase-10 cases, the original 147 Phase 10 cases and 19 recovery cases.
  Evidence directory:
  `phase10-recovery-backend-full-20261112T110426Z-bf7dbf6a315d466983868f3cef7cd1b4/`.
  JUnit and `database-event-correlation.json` confirm the three captured
  1205/1213 events belonged to passing intentional lock tests. There were no
  2013/2006 disconnects or observer errors; the observer executed no SQL.
- **12 November, exact four prior backend failures:** **4 passed**, exit **0**,
  7.27 seconds; evidence suffix
  `original-four-20261112T110204Z-64df32f1d66641b488f187cad7e5eb61/`.
- **12 November, recovery tests with neighbors:** **38 passed**, exit **0**,
  68.01 seconds; evidence suffix
  `target-20261112T110248Z-7bd6ba0c9e4b4d2d883c96f738885904/`.
- **12 November, latest normal complete frontend:** **499 passed in 19 files**,
  **129.45 seconds**, exit **0**, finished `2026-11-12T11:22:13Z`.
  Evidence: `phase10-recovery-frontend-normal-b-f1e2e94f13f64ae0b376462edc250d42.{log,json}`.
- **16 November, normal complete frontend repeat:** **499 passed in 19 files**,
  **138.72 seconds** (142.262 shell), exit **0**, finished
  `2026-11-16T16:17:48Z`. Evidence prefix:
  `phase10-recovery-frontend-normal-repeat-20261116-915efb6314794037ae01ae55ae95a3bb`.

The earlier recovery normal run had **498 passed / 1 failed**, exit **1**, and
the instrumented full diagnostic had **499 passed**, exit **0**. Exact three-
and five-case rechecks also passed. All 146 frontend baseline files were
byte-identical before the final README refresh; application/test code and all
21 tested Phase 10 JavaScript/JSX files still retain their captured hashes.
Tracing showed lazy module loading before HTTP requests and
normal route/query completion, but did not reproduce a failing traced deadline.
Therefore the prior Catalog and reviewed-navigation failures are recorded as
timing variability that passed recovery reruns; no frontend application bug fix
or rendered-browser verification is claimed. Original failures remain in their logs.

### Final preservation and schema comparison

On **16 November**, `phase10-recovery-final-preservation.py` exited **0**:
all **45 tables**, all **45 schemas**, physical table names and head
**20261110_01** match the immutable recovery baseline. Of **325 baseline files**,
**319 are identical** and six expected paths differ: the three Python
implementation/verifier/fixture files and this report plus the root/frontend
README status refreshes. Two recovery test files were added. No file is missing
or unexpectedly modified.
Result: `data/processed/phase10-recovery-final-preservation.json`.

`phase10-final-preservation.py` also exited **0** after the final regressions.
All **38 original tables** match original row counts, complete original-column
hashes, mapped columns and physical order. Schema matches except the two
approved reviewed-origin CHECK extensions. All seven new tables are **empty**.
Owner data remains 11 products, seven categories, five suppliers, 100 historical
sales, two POS sales, two returns, two inventory batches, five movements and the
original model metadata/artifacts.

Against the original **295-file** preflight, **271 files are identical**,
**24 are the intended modified paths**, **32 are new** and none are missing.
Protected groups all match: four private environments, five dependency
manifests/lockfiles, eight prior migrations, 11 Node files, infrastructure,
six original dataset files, four existing ML artifacts, original business
services, native Phase 9 source and the unchanged 20-feature/legacy history
functions. No credentials or owner rows are published in evidence.

The benchmark archive remains **22,416,355 bytes**, SHA256
`12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
Both original named volumes retain creation `2026-10-30T17:46:03Z`, driver
`local`, and original container IDs. Final queue/unacknowledged/active counts
are **0/0/0** and application ports **18000/3001/55173 are free**.
Results: `phase10-final-preservation.json`,
`phase10-recovery-final-preservation.json`, `phase10-final-infrastructure.json`.

The prior failed coverage-review response had durably committed a coverage row,
audit and intent. Guarded independent cleanup proved exact UUID ownership before
deleting captured IDs; all 45 recovery and 38 original table hashes matched
afterward. Evidence: `phase10-recovery-retained-5672ccf273554dcda12a10a109529c5d-{proof,cleanup}.json`.

### Complete real live flow: 16 November

The full command actually ran from `2026-11-16T16:19:25Z` to
`2026-11-16T16:21:29Z` and exited **0**:

```bash
python scripts/verify_reviewed_dataset_flow.py --pause-for-restart --verify-celery-refusal
```

Evidence: `phase10-live-evidence-b07f74cb95274ae0ab7fe9962fc95f66.json` and
`phase10-recovery-full-live-run-20261116-2628139fbe584930937f220d72778798.json`.
All existing verifier steps ran, including the 140 day reviews, overlapping
native sources, exact five-window/280-cell stitching, concurrent **201/200**,
one audit/intent, changed-body refusal, ADMIN/CASHIER/foreign-store checks and
native TEST policy refusals.

Real task **`86c03c0a-af33-4fbf-9a51-2f32fb112d62`** was received and executed by
the owned, unpatched solo Celery worker. Its business run changed **QUEUED →
FAILED** because native sources remained TEST. It failed before claim/fitting:
`started_at` and `claim_token` remained null, broker acknowledgement completed,
and zero model/evaluation/release rows were created. The worker log has exactly
one received and one succeeded event for this UUID; Celery execution completion
is distinct from the deliberately refused business training result. Safe log
correlation: `phase10-recovery-celery-evidence-20261116.json`.

The separate pure engineering experiment fitted the real CPU 60-tree model and
baselines using exactly 280 synthetic cells, the unchanged 20 features and
two validation/one test origins. Native model/manifest hashes, dependency
metadata and reload passed. Temporary artifacts were removed after checksum
proof; no operational model was registered or activated.

The complete backend run also passed
`test_authentic_reviewed_export_roundtrips_native_xgb_and_never_activates`,
`test_worker_pins_dataset_and_approval_and_deduplicates_delivery` and
`test_reviewed_release_remains_explicitly_unsupported_after_evaluation`.
Their controlled fixtures confirm inactive evaluated models and explicit
`REVIEWED_RELEASE_UNSUPPORTED`; they do not promote native synthetic sources.

At the verifier's restart pause, only the recorded API was restarted:
PID **21676 → 7892**, with executable/creation/command ownership checks and
successful health on port 18000. Immutable manifests, approvals, lineage,
audits, same-key replay and the original receipt survived. A late real CSV
import then invalidated coverage and both manifests while leaving their saved
cells/hash/audits and stock intact. Evidence:
`phase10-recovery-live-restart-evidence-20261116.json`.

The verifier's final original-38-table and protected-file checks passed. Only
individually captured UUID fixture IDs and verified temporary artifacts were
removed. Native sources were never promoted to genuine training eligibility.

### Final post-live checks: 16 November

- Node `npm test`: **8 passed**, zero failed/skipped, **839.7681 ms**, exit **0**.
  Evidence directory: `phase10-recovery-final-node-20261116T162344Z-da984f9f1391457d88a44040e7d545d5/`.
- React `npm run build`: **passed**, 2,923 modules, 2.02 seconds, exit **0**.
  Evidence: `phase10-recovery-final-build-20261116T162341Z-a005d2058c9a467ca83326be7299c5d8/`.
- Ruff over `app tests alembic scripts`: **passed**, exit **0**.
  Evidence: `phase10-recovery-final-ruff-20261116T162342Z-c1ea2464aadb461cbf3c7c61ab70a748/`.
- Changed-file ESLint: **21 files, zero errors/warnings**, exit **0**.
  Evidence: `phase10-recovery-final-eslint-20261116T162339Z-2bb217aebeb04e79856b10affd0aa8df/`.
- Repository ESLint: **15 existing errors in the same seven unchanged files**,
  zero warnings, exit **1**. This remains separate from changed-file checks.
  Evidence: `phase10-recovery-final-global-eslint-20261116T162401Z-c286de1973c34dfda7f9fa203aa5a484/`.
- Alembic current/check: **20261110_01 (head)** and **No new upgrade operations
  detected**, both exit **0**. Evidence:
  `phase10-recovery-final-migration-20261116T162406Z-15e2cb48111d4184af4ef99b5d2d2902/`.
- Real health checks: **eight HTTP 200 identity/status checks**, four direct
  and four through Vite, both commands exit **0**. This includes MySQL SELECT 1
  and Redis PING. Evidence:
  `phase10-recovery-final-health-20261116T162404Z-287065ca8b704ec7ac90c68a3a7d0c66/`.
- Compose configuration, healthy existing MySQL/Redis and original volume/
  container identities: exit **0**. Evidence:
  `phase10-recovery-final-infrastructure-20261116T162402Z-06edd8732fe44358bc7a1b17b3b6d882/`.

The idle worker was stopped after queue/unacknowledged/active counts were all
zero. An initial app shutdown helper hit a process-exit race after closing the
API. Fresh CIM executable/creation/command/parent/port proofs safely completed
the remaining shutdown; ports **18000/3001/55173 are free**. MySQL/Redis remain
healthy with their original named volumes. Handoff evidence:
`phase10-worker-handoff.json`, `phase10-runtime-handoff.json`, and
`phase10-recovery-remaining-process-proof-20261116.json`.

The final post-live backend regression passed **1,264 tests**, **zero failed,
errors or skipped**, one existing warning, **559.04 seconds** (583.553 shell),
exit **0**, on **16 November**. Fresh pytest temp/cache/JUnit are under
`phase10-recovery-backend-full-20261116T162728Z-d9aa588ebb4d47e29dfd94fe0406dfa5/`.
All three recorded database events correlate to passing intentional tests:
Store deadlock **1213 / 34.058 ms**, Product timeout **1205 / 1,028.522 ms**,
Product deadlock **1213 / 3.429 ms**. No unexpected 2013/2006 disconnect or
observer error occurred. The passive observer executed no SQL. Evidence:
`database-event-correlation.json` in that run directory.

The final post-live complete frontend command passed **499 tests in 19 files**,
**144.04 seconds** (145.753 shell), exit **0**, from `2026-11-16T16:37:39Z`
to `2026-11-16T16:40:05Z`. Evidence prefix:
`phase10-recovery-final-frontend-20261116-d0d89523f7524095b58e652fdc3699fa`.
Final original-38/recovery-45 preservation comparisons exited **0**. The document
check exited **0**: all six documents have valid local links and balanced fences,
all **56 inventory paths** match the independent **32-created/24-modified** scan,
and all **21 tested frontend source files** retain their captured hashes.
Evidence: `phase10-final-doc-check.json`. Both pending markers were retained
through that successful check and removed only afterward.

## Historical failures retained for audit

- **11 November complete backend:** 1,243 passed / 1 failed / 3 errors,
  zero skipped, exit 1, 1,774.88 seconds. There were 1,245 unique cases;
  teardown errors were attached to some passed cases. All original 147 Phase
  10 cases passed. The NaN import case returned safe 503 instead of 422;
  three errors involved PyMySQL 2013 during rollback or initial setup COMMIT.
  Evidence: `phase10-backend-full-final-9c2211d791d34134a0281262e025500d/`.
  Four unchanged cases later passed; that did not erase the failed full run.
- **11 November complete frontend:** 494 passed / 5 failed, exit 1,
  543.52 seconds. Final isolated rechecks still failed the first Catalog case
  and two reviewed `Training run #101` lookups. Logs:
  `phase10-final-frontend-tests-20261111.log`,
  `phase10-final-frontend-five-case-isolated-20261111.log`.
- **Two original full live attempts:** `013b0b253b984a7b8b620ff8d8785c60`
  and `ede25d0759bf41248dae96545e062026` exited 1 at concurrent assessment
  with HTTP 503. They never reached worker/restart/stale-source verification.
- **Recovery baseline reproduction:**
  `phase10-live-evidence-3ec58e22151a4fa9b97e7953e36629b6.json` exited 1
  and established the measured Store-lock wait/2013 cause described above.
- **Two verifier-selection failures:**
  `phase10-live-evidence-ea172aaf7b6b4c6abb89d85858b22d9d.json` and
  `phase10-live-evidence-4815b73fdcb94b0ab8f36dec770916cf.json` exited 1
  before assessment. Invoice equality matched more than one possible POS pair;
  candidate hash ordering could select the wrong pair. The repaired selector
  pins native sale/item IDs and retains the independent category assertion.
  The earlier single pass `9570afbb249f406c8fb0142af0620cb7` did not establish
  stability; the later three complete probes did.
- **Durable coverage-review 503:**
  `phase10-live-evidence-5672ccf273554dcda12a10a109529c5d.json` exited 1
  on 12 November. Cleanup correctly stopped at an unknown captured-ID set.
  Independent ownership proof found the coverage/audit/intent committed despite
  the failed response. Their exact UUID-owned IDs were removed with baseline
  equality confirmed; Store-locked recapture now handles that cleanup gap.
  That response's underlying database error number was not captured, so its
  cause must not be described as a proven 2013 timeout.
- **12 November frontend variability:** the unchanged normal run
  `phase10-recovery-frontend-full-a-df9f401e622147c38ed1229a63461c97`
  had 498 passed / 1 failed, exit 1, 332.36 seconds. The instrumented
  `phase10-recovery-frontend-full-context-bail1-028d0707ed6c44dc8e79bb9cd3447781`
  had 499 passed, exit 0, 328.16 seconds. The later normal 499-pass run and
  16 November repeat are recorded separately above. Trace ordering showed
  module loading before HTTP requests; a failing traced deadline was not
  reproduced. No frontend source or assertion was changed to obtain a pass.
- Diagnostic helper startup/open-log hashing and an owned-process shutdown
  race were corrected without changing application assertions or credentials.
  These helper issues are not counted as successful application test commands.
  Earlier final report JSON is archived in
  `phase10-recovery-previous-final-reports-92a160da9b404a1db5c019075002f13e/`.

All engineering evidence names in this report are relative to `data/processed/`
unless a different path is given. No failed full result is replaced by a
subset pass. Recovery retains the unchanged three-second connect/read/write
timeouts, the native Phase 9 collector and legacy `store_history` behavior.

## Final implementation inventory

### Complete implementation file inventory

The complete Phase 10 implementation and recovery contain **32 created and 24 modified files**, classified against the original 295-file preflight snapshot. The 56 unique application/test/documentation paths are listed below. Generated diagnostics, owned-process helpers, logs, UUID pytest caches and build output are ignored engineering evidence under `data/processed/` or `frontend/dist/`; they are not application modules. Final independent preservation and document checks both passed, exit **0**.

Created backend/schema/test files:

```text
python/app/models/reviewed_datasets.py
python/app/schemas/reviewed_datasets.py
python/app/ml/reviewed_data.py
python/app/ml/reviewed_runtime.py
python/app/services/reviewed_datasets.py
python/app/services/reviewed_training.py
python/app/api/routes/reviewed_datasets.py
python/alembic/versions/20261110_01_reviewed_observed_sales.py
python/scripts/verify_reviewed_dataset_flow.py
python/tests/reviewed_helpers.py
python/tests/test_reviewed_windows.py
python/tests/test_reviewed_datasets.py
python/tests/test_reviewed_pipeline.py
python/tests/test_reviewed_training.py
python/tests/test_reviewed_concurrency.py
python/tests/test_reviewed_batching.py
python/tests/test_reviewed_verifier.py
```

Created frontend files:

```text
frontend/src/api/reviewedDatasets.js
frontend/src/store/useReviewedDatasetIntents.js
frontend/src/pages/ReviewedDatasetsPage.jsx
frontend/src/features/reviewed-datasets/validation.js
frontend/src/features/reviewed-datasets/useReviewedDatasetWrite.js
frontend/src/features/reviewed-datasets/ReviewedDatasetShared.jsx
frontend/src/features/reviewed-datasets/AssessmentForm.jsx
frontend/src/features/reviewed-datasets/DatasetLineage.jsx
frontend/src/features/reviewed-datasets/DatasetDetail.jsx
frontend/src/features/reviewed-datasets/ReviewedDatasetsWorkspace.jsx
frontend/src/features/reviewed-datasets/ReviewedModelLineage.jsx
frontend/src/features/reviewed-datasets/validation.test.js
frontend/src/features/reviewed-datasets/ReviewedDatasetFlow.test.jsx
```

Created documentation:

```text
python/README.md
docs/phase-10.md
```

Modified existing backend/test files:

```text
python/app/main.py
python/app/models/__init__.py
python/app/models/ml.py
python/app/ml/data.py
python/app/ml/pipeline.py
python/app/schemas/ml.py
python/app/services/ml.py
python/app/services/serving.py
python/app/workers/ml_tasks.py
python/tests/conftest.py
python/tests/test_schema.py
python/tests/test_imports.py
```

Modified existing frontend files:

```text
frontend/src/api/ml.js
frontend/src/routes/AppRoutes.jsx
frontend/src/features/data-quality/DataQualityShared.jsx
frontend/src/features/ml/MlShared.jsx
frontend/src/features/forecasts/ModelReleases.jsx
frontend/src/pages/MlPage.jsx
frontend/src/pages/MlRunsPage.jsx
frontend/src/pages/MlModelsPage.jsx
```

Modified existing documentation:

```text
README.md
frontend/README.md
docs/api/README.md
docs/architecture/README.md
```

### Remaining limitations and next boundary

Both final post-live backend/frontend regressions, the complete real live flow,
preservation and document checks passed. Phase 10 is **VERIFIED** within the
evaluated-only boundary described in this report.

- Reviewed-origin models support inactive historical evaluation only.
  `REVIEWED_RELEASE_UNSUPPORTED` explicitly blocks release and activation.
  Native TEST/UNVERIFIED history is never promoted to real training eligibility.
- Repository-wide ESLint retains 15 pre-existing errors in seven unchanged
  files. Changed-file lint is clean; this does not claim global lint passed.
- Earlier UI timing failures passed unchanged recovery runs, with no proven
  frontend correctness defect. A rendered browser walkthrough remains
  unperformed; component/HTTP results do not prove browser interaction,
  scanner/printer hardware, production performance or genuine retail accuracy.
- The controlled model experiment and real worker refusal are synthetic
  engineering evidence. Successful genuine-history operational training and
  reviewed model release are not claimed.

Recommended Phase 11 boundary, after Phase 10 signoff and a separate user request:
scoped procurement/purchase-order planning using the existing supplier, receiving
and inventory contracts. It must preserve FastAPI's authoritative stock ownership,
store isolation, idempotency and FEFO rules. Any reviewed-origin release/activation
extension needs its own complete provenance design and verification first.
No Phase 11 implementation is included.
