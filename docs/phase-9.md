# Phase 9: source reconciliation and verified daily coverage

Implementation date: 2026-11-08 (Asia/Karachi). Phase 9 only.

The ADMIN data-quality workspace reviews provenance, possible duplicated source
facts, day-level evidence and a disconnected normalized daily preview. It does
not create a second POS/inventory system or connect new labels to forecasting.

## Verification status

**Phase 9 is complete.** Final regression passed **1,098 backend tests**,
**437 frontend tests** and **8 Node tests**. Production build, changed-file lint,
real MySQL concurrency, HTTP/Vite/restart and preservation checks passed.
Full lint retains the 15 existing diagnostics; browser automation was unavailable.
The preview remains disconnected from training, and no later phase was started.

Preflight captured **360 file hashes and all 30 existing application tables**
at applied revision `20261107_01`, before editing existing application files.
The file checkpoint includes two early unregistered Phase 9 UI drafts
(`useDataQualityWrite.js` and `useDataQualityIntents.js`); they are Phase 9
creations in the inventory below, rather than prior user source files.
The current owner data includes
**11 products, 7 categories, 5 suppliers, 100 historical sales, 6 imports,
2 batches, 2 stock receipts, 5 movements, 2 POS sales, 2 returns,
3 users and 3 memberships**. These newer POS/customer-testing records supersede
older phase reports' counts. All are protected, including TEST/DEMO records.

Existing frontend regression passed **358 tests in 15 files**, 221.39 seconds;
Node passed **8 tests**, no skips, 1,754.05 ms. Initial backend preflight passed
**1,010 cases** with one existing warning, one transient MySQL read timeout and
one migration-head assertion that saw our new unapplied draft. The draft was
moved out of discovery; both exact affected cases then passed in **1.25 seconds**.
The initial full command is not represented as a clean pass. Final full backend
regression included every prior case after the reviewed migration and passed.

The existing four HTTP service identities passed both directly and through
Vite. Compose configuration passed; original MySQL/Redis containers and named
volumes were reused, healthy, loopback-only, with original volume creation
identity `2026-10-30T17:46:03Z`. No process or infrastructure duplicate was started.
Private environment files already contain approved ports 18000/55173 and local
CORS/proxy settings; Phase 9 preserves them.

## Additive schema and ownership

Reviewed revision **`20261108_01`**, after `20261107_01`, adds eight tables:

- `sales_source_registry`: current store source identity, classification,
  enabled/required-daily policy, declared register/export scope and version.
- `sales_source_events`: immutable actor/reason/evidence/state/version/hash
  for creation and policy changes.
- `sales_day_coverage`: current store/local-day reviewed state, optimistic
  version, immutable-source/policy fingerprint and explicit evidence snapshot.
- `sales_day_coverage_events`: append-only review/reopen transitions and
  retained prior evidence, actor, reason, timestamp, version and content hash.
- `sales_overlap_cases`: stable imported/POS fact pair, conservative match
  evidence and current review version/state.
- `sales_overlap_resolutions`: append-only reasoned decisions and referenced
  source evidence; original transactions remain unchanged.
- `sales_training_preview_snapshots`: bounded immutable daily contract,
  explicit source selection, lineage, checksum and creation metadata.
- `sales_quality_write_intents`: store-scoped durable operation key, operation
  and normalized payload digest, actor and frozen result for safe replay.

The only old-table addition is unique `(id,store_id,product_id)` on
`historical_sales`, enabling a true same-store/same-product overlap foreign key.
No original columns/values change. Cases also reference the POS item with the
same store/product; events/resolutions reference their same-store parent and
actors reference current-store memberships. InnoDB/utf8mb4, restrictive deletes,
unique pair/key/date/version fences and supporting store/date indexes apply.
There are **38 mapped application tables plus `alembic_version`**.

Root reviewed the static migration and generated offline SQL before applying it.
The reviewed DDL contains eight new tables/indexes, the single supporting unique
key and the Alembic revision update. Upgrade refuses unexpected existing quality
tables/support keys. Downgrade refuses populated quality/audit/preview tables.
No older migration, operational fact, balance or saved model is rewritten.

## Provenance and source registry

`IMPORTED_HISTORY` remains the original source-system/invoice/line namespace
with import/row identity. `POS_LIVE` remains completed immutable POS sale/item
identity; its stable quality-registry identity is `LIVE_SMARTSTOCK_POS`.
Source identity and kind cannot change through policy updates. ADMIN names the
feed/register scope and classifies it TEST, UNVERIFIED or VERIFIED_REAL.

Source discovery is read-only and does not seed the owner's registry. Existing
test/demo/benchmark/Favorita source names are labelled TEST; other unregistered
feeds remain UNVERIFIED. Test/demo names or labels cannot be promoted to genuine
retail history. Verified real identity and explicit receipt namespace mappings
require an evidence reference. A synthetic fixture can exercise reviewed source
coverage while staying TEST; its preview remains INELIGIBLE.

No registry entry verifies a physical till close automatically. Policy changes
append source events and invalidate dependent fingerprints. Existing history,
invoice namespaces, POS receipts and return records remain authoritative.

## Candidate matching and no-double-count rules

GET overlap analysis computes bounded deterministic candidates and writes
nothing. Each SHA256 case identity includes store, imported fact ID and POS
item ID. The conservative candidate scope is the same product and store-local
sale day; quantity/price equality are supporting flags, never proof.

Only an administrator-reviewed `SMARTSTOCK_RECEIPT` namespace with exact receipt
number/line position receives `EXPLICIT_RECEIPT_MAPPING`. Other same-product/day
pairs remain POSSIBLE_MATCH, including different quantities for split/aggregated
exports. A different invoice namespace is never globally equated. Identical
values can still be distinct real sales. No match auto-deduplicates anything.

An explicit audited POST scan persists candidate evidence. ADMIN then selects
DISTINCT, DUPLICATE_EXCLUDE_IMPORTED, DUPLICATE_EXCLUDE_POS or EXCLUDE_BOTH with a
reason, evidence reference, optimistic version and fresh day fingerprint.
Later decisions append evidence rather than editing/deleting source rows.

Preview quantities aggregate each retained immutable fact once. Open candidates
make affected observations unknown and block readiness. Contradictory keep and
exclude instructions block the preview. Duplicate-connected components may
retain at most one underlying observation; pairwise exclusions cannot retain
two exports that both duplicate one POS item. Split/aggregated representations
that cannot satisfy this rule remain blocked for future group reconciliation.

Multiple retained imported source namespaces for the same product/day are also
refused: Phase 9 has no import/import identity decision workflow and cannot
assume those feeds additive. Explicit single-source policy remains available,
with every excluded fact/reason visible. No original date/transaction vanishes.

## Coverage, real zeros and stale evidence

UNKNOWN means no reliable completeness evidence. INCOMPLETE means expected
sources/evidence are missing. CONFLICT indicates unresolved overlap candidates.
VERIFIED_COMPLETE requires explicit ADMIN evidence covering every required and
observed source, declared register/export scope, full-day close/export references,
missing flags, open/closed state, interruptions, reviewer and reason. Mere POS
or import row presence never establishes a complete day.

Only a **prior store-local day** can be verified complete. Current partial and
future days are rejected. Store timezone comes from MySQL, with UTC boundaries
derived using that timezone rather than accidental UTC calendar dates.

A true per-product zero needs all of the following:

1. Verified complete source coverage for an open prior day.
2. Explicit source close/export evidence and no unresolved overlaps.
3. ADMIN attestation that the product was applicable/offered that day, using
   `applicable_product_ids`; the current catalog alone is not historical evidence.
4. No actual positive imported/POS facts for that product/day.

Excluding positive facts by policy/duplicate decisions never creates a zero.
Missing product applicability remains UNKNOWN/null. A closed day remains CLOSED
and is not zero open-day demand. Known interruptions prevent complete attestation.

Daily reviewed source fingerprints include bounded immutable source facts,
return events, registry/decision policy, product identity/status and timestamped
inventory context. New POS/import/return facts or policy/resolution changes
make an older review effectively STALE. GET derives staleness without mutation.
Explicit re-review/reopen appends a new version/event and retains old evidence.
Preview staleness also includes reviewed coverage fingerprints, so reopening a
day invalidates an older preview even if source transactions did not change.

## Returns and inventory context

Reconciliation shows separate imported gross units/line counts, POS gross
completed units/line counts, return quantities and cash refunds. Returns use
their own return event business date, preserving original sale dates. Preview
gross observed quantities never subtract a return or damaged refund silently.
Return units remain a separately named field. No financial blended total is
presented as a trusted training target.

Inventory context reports timestamped movements, first recorded tracking event,
damage/expiry-disposal quantities and UNKNOWN/PARTIAL status. It does not
reconstruct historical opening inventory, all-day stock availability, an exact
stockout calendar or lost customer demand. These caveats are returned and shown
with the preview; no reconciliation read modifies a batch or stock movement.

## Disconnected normalized preview

The preview is a versioned `smartstock.observed-sales.v1` snapshot. Its target is
OBSERVED_SALES and its return policy is SEPARATE_RETURN_EVENT_DATE. It contains
local date/store/product/SKU, exact Decimal quantity or null, selected source
policy/version, source facts/exclusions/lineage, reviewed coverage, return units,
inventory context, blockers and warnings. Contract checksums and source/policy/
coverage fingerprints make its provenance inspectable.

States are INELIGIBLE, REQUIRES_REVIEW and ELIGIBLE_PREVIEW_ONLY. TEST/unverified
selected sources, incomplete/stale/conflicted coverage, unknown historical
product scope, unresolved/contradictory overlap and incompatible imported
namespaces never become a fake ready-for-training result. Every response has
`training_connected:false`. Even an eligible quality preview does not prove
sufficient continuous genuine history or change existing model eligibility.

Bounded development limits: 31 inclusive days, 5,000 source facts, 100 current
products, 1,000 product/date cells, 1,000 conservative candidate pairs, 100
registry sources and 20 selected sources. Oversized analysis refuses explicitly
rather than silently truncating facts. Dates/candidates/lists and audit endpoints
are paginated. No all-history export, automatic merge or training adapter is added.

## Transactions, replay and authorization

Every route validates JWT-backed active user/store/membership and requires ADMIN.
CASHIER receives 403; foreign/missing source/case/preview IDs receive 404.
Strict schemas reject client store/actor/role assignments. Private success,
validation and error responses carry no-store, and safe domain codes contain
no SQL, paths, credentials or raw sensitive environment values.

Audited writes capture primitive auth IDs, clear the authentication read
snapshot, lock the existing store row first, then re-read current user/store/
membership and intent state. This shares POS/import admission ordering. Changed
content during review returns SOURCE_STALE; optimistic versions prevent two
admins from overwriting a decision. Same normalized key/body returns the frozen
result; changed operation/content with the same store key returns 409.

The result/event/intent commit atomically. Failure rolls everything back; only
MySQL 1205/1213 retry up to three whole transactions. Crash or uncertain transport
retains the exact key/payload for explicit safe retry. A write replay stays the
original audited response; a fresh GET reveals current derived stale state.
No queue/Celery worker participates in source review consistency.

## API and React workspace

See [full API contracts](api/README.md#phase-9-audited-sales-source-quality-and-disconnected-previews).
Routes use `/api/data-quality`: sources, days/detail/review/reopen,
overlaps/detail/scan/resolve, reconciliation, training-preview/create/detail,
summary and bounded source/day/overlap audit history.

ADMIN routes are `/app/data-quality`, `/sources`, `/days`, `/overlaps` and
`/training-preview` under that prefix. Screens explain current-store source
review, separate POS/import audit, missing evidence and disconnected forecasting.
Review confirmations show the immutable proposed intent; timeout/unknown result
freezes edits for same-key retry. Query keys and memory intents are session/store
scoped; logout/store/role changes clear them and reject delayed completions.
Existing Products, Inventory, Imports, POS, ML, Forecasts, Reorder and Getting
Started workflows remain intact. No unrelated onboarding work is introduced.

## Files

Phase 9 created **24 source/documentation files**:

```text
docs/phase-9.md
python/alembic/versions/20261108_01_sales_data_quality.py
python/app/models/data_quality.py
python/app/schemas/data_quality.py
python/app/services/data_quality.py
python/app/api/routes/data_quality.py
python/scripts/verify_data_quality_flow.py
python/tests/data_quality_helpers.py
python/tests/test_data_quality.py
python/tests/test_data_quality_concurrency.py
python/tests/test_data_quality_schema.py
frontend/src/api/dataQuality.js
frontend/src/store/useDataQualityIntents.js
frontend/src/pages/DataQualityPage.jsx
frontend/src/features/data-quality/DataQualityShared.jsx
frontend/src/features/data-quality/SourceWorkspace.jsx
frontend/src/features/data-quality/DayWorkspace.jsx
frontend/src/features/data-quality/OverlapWorkspace.jsx
frontend/src/features/data-quality/PreviewWorkspace.jsx
frontend/src/features/data-quality/QualityOverview.jsx
frontend/src/features/data-quality/useDataQualityWrite.js
frontend/src/features/data-quality/validation.js
frontend/src/features/data-quality/DataQualityFlow.test.jsx
frontend/src/features/data-quality/validation.test.js
```

It modified **15 prior files**:

```text
README.md
docs/api/README.md
docs/architecture/README.md
python/app/main.py
python/app/models/__init__.py
python/app/models/imports.py
python/tests/conftest.py
python/tests/test_schema.py
frontend/README.md
frontend/src/routes/AppRoutes.jsx
frontend/src/layouts/AuthenticatedLayout.jsx
frontend/src/features/pos/cache.js
frontend/src/features/imports/useImportWrite.js
frontend/src/features/catalog/useCatalogWrite.js
frontend/src/features/inventory/useInventoryWrite.js
```

Two created UI drafts were already in the initial checkpoint; consequently the
baseline-relative comparison reports 22 newly appearing files and 16 changed
hashes (15 prior files plus the updated `useDataQualityWrite.js` draft).

Generated preflight hashes, reviewed SQL, test temp/cache directories, runtime
logs/process registry, restart proof and live evidence stay Git-ignored under
`data/processed/phase9-*`. No dependencies were installed/updated. Existing
manifests, private environment settings, prior migrations, original source facts,
POS/inventory algorithms and ML/worker adapters remain unchanged.

## Exact Windows Git Bash commands

Current private `.env` files persist the approved local ports. Explicit overrides
below are also supported. Start each application in its own terminal only when
its listener is absent. Reuse healthy existing services rather than starting a
duplicate listener.

At handoff, only the temporary verification API/Node/Vite process trees were
stopped after exact process-identity checks. Ports **18000, 3001 and 55173** were
successfully bound and released to prove they are free for these terminals.
MySQL/Redis remain running. Evidence is
`data/processed/phase9-runtime-handoff.json`; no unrelated process was stopped.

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

No ML worker is needed for data quality. Preserve any existing worker/jobs;
do not enable Celery Beat. Health and test commands:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
BACKEND_PORT=18000 FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
cd python
source .venv/Scripts/activate
P9_STAMP=$(date +%Y%m%d-%H%M%S)
P9_ROOT="$(cd .. && pwd -W)"
python -m pytest -q --basetemp="$P9_ROOT/data/processed/phase9-pytest-temp-$P9_STAMP" -o "cache_dir=$P9_ROOT/data/processed/phase9-pytest-cache-$P9_STAMP"
python -m ruff check app/models/data_quality.py app/schemas/data_quality.py app/services/data_quality.py app/api/routes/data_quality.py tests/data_quality_helpers.py tests/test_data_quality.py tests/test_data_quality_concurrency.py tests/test_data_quality_schema.py scripts/verify_data_quality_flow.py
python scripts/verify_data_quality_flow.py --pause-for-restart
cd ../frontend
npm test -- --maxWorkers=1
npm run build
npm run lint
cd ../nodejs
npm test
```

Each pytest temp/cache directory must be fresh, generated and project-owned.
Normal `python -m pytest -q` works where system temp/cache permissions allow it.
The synthetic verifier snapshots original business facts, commits only UUID-owned
fixtures and deletes only individually captured IDs after all ownership proofs.
Run pause mode interactively; at RESTART_READY reload only the identified
SmartStock API, wait for health, then press Enter. It is not a real retail pilot.

Open <http://localhost:55173/app/data-quality> and
<http://localhost:18000/docs>. Stop foreground applications with Ctrl+C in their
own terminals. Wait for any actual ML jobs to finish before worker shutdown.
Stop infrastructure from the project root with `docker compose down`, preserving
named volumes. Never use the volume-removal option or stop unrelated listeners.

```bash
# First press Ctrl+C in each application terminal.
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

## Verification and preservation evidence

All final commands below completed successfully unless explicitly marked as a
known limitation. Application and test source was frozen before the final runs;
only documentation and the ignored preservation checker changed afterward.

- Full backend regression: **1,098 passed, zero skipped**, 656.77 seconds,
  exit 0, with one unchanged Starlette/httpx deprecation warning. All 1,012
  prior cases and 86 new cases passed. Guarded committed-fixture cleanup and
  transaction rollback teardown passed. The run used fresh ignored
  `phase9-final-full-temp-cd049103442546e2859f6dbcbf2d3552` and
  `phase9-final-full-cache-cd049103442546e2859f6dbcbf2d3552` directories;
  use the newly generated paths in the commands above when rerunning.

- New backend scope: **86 passed, no skips**, 119.95 seconds, with one existing
  Starlette/httpx warning. This includes eight genuine independent-session
  MySQL race tests, schema constraints, immutable audit/atomic rollback guards,
  a 1,000-edge duplicate graph, source/coverage/refusal semantics and exact
  operational-table no-mutation checks.
- Final serial frontend: **437 passed in 17 files**, 152.38 seconds, including
  all 358 prior tests and 79 new cases. The unchanged Catalog/ML subset also
  passed 71 cases in 45.69 seconds. Earlier overlapping/suspended runs exposed
  timing failures in those existing tests; no assertions or timeouts were
  weakened. The final serial command passed completely.
- Frontend production build: passed, 2,912 modules, 5.38 seconds. Changed-file
  ESLint: zero errors/warnings. Full ESLint was run and still fails with exactly
  the original **15 errors in seven unchanged files**: `api/health.js`,
  `ProtectedRoute.jsx`, auth `validation.js`, `InventoryProductPicker.jsx`,
  `InventoryShared.jsx`, `LoginPage.jsx` and `ReceiveStockPage.jsx`.
- Node: **8 passed, no skips**, 1,754.05 ms. No Node source or dependencies changed.
- Alembic: `20261108_01 (head)`; `alembic check` reports no new upgrade
  operations. Compose configuration passes; the existing MySQL 8.4 and Redis
  7.4 containers are healthy on loopback ports 23306/6379. After an overnight
  Desktop shutdown, only these existing containers were restarted, retaining
  their identities and named volumes.
- All four HTTP health identities passed directly and through Vite on 55173.
  The final proxy recheck returned HTTP 200 for FastAPI, MySQL, Redis and Node.

The real HTTP verifier completed all five evidence groups, including two cash
POS sales, a damaged fractional return, the existing two-stage external import,
mapped and unresolved candidates, audited duplicate exclusion, explicit
synthetic close evidence, a true observed zero, concurrent same-key review,
late import staleness, explicit reopening, ADMIN/CASHIER and foreign-store
checks, and actual owned FastAPI restart/readback. Original receipt, balances,
frozen preview and idempotent review evidence survived the restart. Concurrent
identical review responses were 201/200 with one committed version/event.

Evidence is `data/processed/phase9-live-evidence-c2a7cab21c464a649880c2b80d1ca23a.json`;
restart ownership proof is `data/processed/phase9-restart-evidence.json`.
The verifier exited zero and removed only individually captured UUID-owned
fixtures after all ownership checks. Its final original-30-table comparison
matched. Synthetic TEST evidence never becomes genuine retail training history.

The final preservation checker exited **0** after all test processes finished:

- Every original row, row count and row checksum in all **30 existing tables**
  matches preflight; baseline metadata columns and physical column sets match.
  Existing products, imports, receipt numbers, allocations, refunds, stock
  balances/movements, memberships, training runs and model records are intact.
- All eight new quality tables are empty after strict fixture cleanup. No owner
  source was automatically registered, classified or attested. The reviewed
  supporting historical-sales unique key and head revision match expectations.
- Of **360 checkpoint files**, none are missing, **344 are unchanged** and
  **16 have expected Phase 9 modifications**, including the early UI draft.
  There are **22 newly appearing files** in that hash comparison, corresponding
  to 24 Phase 9 creations after accounting for the two early drafts.
- Protected hashes match for all four private environment files, five dependency
  manifests, seven prior migrations, seven saved ML artifact files, nine ML/worker
  source files, eight POS/inventory source files, eleven Node files and three
  infrastructure files. The original Favorita archive size and SHA256 match.
  No packages were installed/updated; original named Docker volumes were retained.

The first audit-helper run flagged only `stock_movements`: it incorrectly
compared preflight ORM column ordering to physical MySQL ordering. Its row hash
already matched. Phase 8 had appended allocation columns after `created_at` in
MySQL. Correcting the ignored helper to compare the recorded metadata order and
physical column **sets** made the audit pass; no database or baseline changes
were made. The result is `data/processed/phase9-final-preservation.json`.

At handoff the exact three recorded application process trees (seven processes)
were stopped only after executable/command/start-time/parent ownership checks.
All three application ports were successfully bound/released afterward.
MySQL/Redis were left healthy; their original volumes were not removed.

The browser inventory was attempted and returned no apps/browsers, native pipe
unavailable (OS error 2) and browser-access host unavailable. Component/HTTP/build
checks are independent evidence, not a rendered click-through or hardware test.

## Real-user manual verification checklist

1. Sign in with the existing ADMIN and confirm the current store. Open Data
   Quality without changing existing transactions or source classifications.
2. Inspect discovered feeds. Leave demonstration/test imports TEST; do not
   declare them real history. Register real sources only with actual identity,
   scope and evidence. Review the append-only source audit.
3. Inspect a bounded date range's separate imported/POS/return facts and source
   overlap candidates. Similar values are not automatic duplicates.
4. Where actual evidence exists, explicitly scan and review one candidate;
   inspect reason, original facts, version and retained earlier audit.
5. Review a prior day only with actual all-register/export evidence. Missing
   sources/interruptions stay incomplete. Explicitly attest product applicability
   for any evidenced zero. Current partial/closed days are not open zero demand.
6. Open the training-readiness preview. Inspect blockers, null calendar gaps,
   explicit exclusions, separate event-date returns and UNKNOWN/PARTIAL stock
   context. It must say it is disconnected from training.
7. As CASHIER, confirm navigation and direct quality APIs are denied. Existing
   cash checkout/own receipt access must continue independently.

## Limits and next phase

There is no payment settlement/register-close ledger, independent verification
of a human's external evidence reference, exact historical assortment/stockout
calendar, counterfactual lost demand, automatic POS/import merge, active ML
adapter, retraining/activation, 14/30-day horizon, scheduler, WebSocket, purchase
order, external connector, offline synchronization or production deployment.

Recommended Phase 10 is a separately reviewed, explicitly opted-in POS-source
training adapter only after source coverage, overlap decisions, provenance,
continuous real-history requirements and source-quality tests support it.
Split/group and import/import identity reconciliation may need further work
before that integration. No later phase is started automatically.
