# Phase 8: cash POS, atomic FEFO sales and audited returns

Implementation and verification date: 2026-11-07 (Asia/Karachi).

Phase 8 adds a real current-store cash checkout to the existing FastAPI-owned
inventory system. Completed sales, per-batch allocations and signed ledger
movements commit in one MySQL transaction. Administrator returns append cash
refund evidence and optionally restore explicitly sellable original batches.
Imported history and the Phase 6/7 forecasting source adapters remain separate.
No Phase 9 work, payment gateway, stock synchronization or onboarding is included.

## Verification status

Phase 8 implementation and verification are complete. The final full backend
run passed **1,012 tests**, the frontend passed **358**, Node passed **8**, and
the frontend production build and changed-file lint passed. Real MySQL races,
HTTP through Vite, an owned API restart and guarded fixture cleanup passed.
Repository-wide frontend lint retains fifteen existing errors; an actual browser
was unavailable. Detailed results and preservation evidence appear below.

Preflight actually passed before existing application or test files changed:

- Backend: **878 passed**, one existing Starlette/httpx deprecation warning,
  357.01 seconds.
- Frontend: **289 passed**, 181.72 seconds with one worker.
- Node: **8 passed**; its service and dependencies are unchanged.
- Existing MySQL and Redis containers were reused and healthy; named volumes
  retain their identities. Compose syntax, read-only schema inspection and
  preservation snapshots were executed before implementation.
- A new host restriction reserves TCP 7982-8081, including the default FastAPI
  port 8000. Original Phase 8 verification used **18000** for FastAPI and
  a runtime Vite proxy override. React used **55173** because 5173 is also
  Windows-reserved. Private environment files remained intact at that point;
  the subsequent authorized local configuration change is recorded below.

The original Phase 7 empty-store counts are historical. This Phase 8 preflight
found the existing store **364**, including **10 products, 7 categories,
5 suppliers, 100 imported historical sale rows, 6 imports, 1 inventory batch,
1 movement, 2 users and 2 memberships**. All existing records are protected,
including owner-imported records named TEST or DEMO. Verification creates only
new UUID-owned isolated stores and never resets the owner's account or data.
The preservation baseline covers **320 existing files and all 24 existing
application tables**, including artifacts and the existing Kaggle archive.

## Additive schema and ownership

Alembic revision **`20261107_01`** follows `20261102_02`. Its reviewed upgrade
creates six tables and adds two nullable allocation references to the existing
`stock_movements` table. Existing movement values are not rewritten. All older
applied migrations remain unchanged. There are thirty mapped application
tables plus `alembic_version`; application startup performs no DDL.

- `pos_sales`: store/actor, unique immutable receipt number, case-sensitive
  store operation key and normalized payload hash, COMPLETED/POS_LIVE/CASH/PKR
  policy, store-local business date, UTC timestamp, display snapshots, exact
  subtotal/zero-tax/total/tender/change and frozen initial receipt JSON.
- `pos_sale_items`: first-scan line position, original current-store product,
  name/SKU/barcode/unit/price snapshot, aggregated quantity and rounded amount.
  A product occurs once per sale. Its line amount is checked against exact
  quantity times unit price rounded to two decimals.
- `pos_sale_batch_allocations`: original sale item, product and physical batch,
  batch number/expiry snapshot and allocated quantity; one allocation per
  original sale item and batch.
- `pos_returns`: original store/sale, ADMIN actor, separate store operation
  key/hash, mandatory reason, event business date and exact cash refund amount.
- `pos_return_items`: original sale and line, quantity, cumulative-delta cash
  refund, explicit physical-restock decision and recorded condition.
- `pos_return_allocations`: original sale allocation and sale item, returned
  quantity and restocked flag, preserving batch lineage even for damaged goods
  that do not reenter inventory.

Composite foreign keys enforce same-store product, original item, sale and
batch relationships. The ledger's new `pos_sale_allocation_id` and
`pos_return_allocation_id` are unique nullable hooks with store/product/batch
composite FKs. SALE requires a negative quantity and its sale allocation;
RETURN requires a positive quantity and its return allocation. Both require
an actor, batch and appropriate document reference. Other movement types keep
both hooks null. The dependency direction is ledger -> allocation -> item ->
document, with no FK cycle.

InnoDB/utf8mb4, restrictive deletes, store/date/actor/product/batch indexes,
DECIMAL(14,3) quantities and DECIMAL(12,2) money reuse existing conventions.
Receipt numbers use a server-generated date plus UUID and a database unique
constraint, without a racy maximum-plus-one counter. Upgrade preflight refuses
unexpected POS tables/columns or legacy unreviewed SALE/RETURN movements.
Downgrade refuses populated POS/audit evidence. No reset, truncation,
`create_all()`, prior-migration edit or volume removal is used.

## Checkout transaction, cash and replay

A cart is unposted browser memory and can be discarded. The backend writes
only finalized COMPLETED sales; there is no silent void of a posted receipt.
The quote is a read-only point-in-time preview and does not reserve stock.

Posting derives active user, current membership and store from authentication.
It serializes on the existing store row, rechecks authorization with current
locking reads, locks selected products in ascending ID order, then locks batches
in product/FEFO order. This shares the Phase 4 receipt/adjustment store lock.
Price, active status, initialization, expiry and sellable quantity are rechecked
under those locks. Stock, sale header/items/allocations and negative movements
commit together; any error rolls the entire operation back.

FEFO consumes the earliest unexpired expiry date, batch ID as tiebreaker, with
no-expiry batches last. Expiry on the current store-local date is sellable;
earlier expiry is excluded. Missing inventory initialization is distinct from
known zero and rejects checkout. Fractional quantities retain three decimals.
Repeated scans merge quantities, preserving the first-seen product order.

The server uses current catalog selling prices. Each submitted line includes
its cashier-reviewed unit price, and posting includes the reviewed total.
A changed price/total returns 409 `PRICE_CHANGED`, requiring another explicit
review. Conflicting reviewed prices on duplicate scans are rejected. All
quantities/money use exact Decimal strings or whole integers; JSON floating
point, nonfinite values, negative quantities/prices, excess scale and overflow
are rejected. Each aggregated line rounds half-up to cents; subtotal sums
those rounded lines. No discounts, tax configuration, surcharge or external
payment is implemented. The explicit local development policy is zero tax,
cash only, PKR, tender at least total and exact nonnegative change. This is not
a tax-compliance or payment-authorization claim.

Store-scoped case-sensitive operation keys and immutable normalized hashes
guard sale and return posting independently. Same intent returns the original
result with HTTP 200; a new sale/return returns 201. Same key with different
payload returns 409 without mutation. Concurrent identical requests commit
one sale/refund and one set of inventory movements. Authorization is checked
before replay; another cashier cannot recover someone else's key/receipt.

The initial sale receipt response is frozen in `receipt_snapshot`. POST replay
stays byte-equivalent even after later returns. GET receipt/recovery presents
that unchanged original sale plus linked return evidence and current net values.
A transport timeout or uncertain server response preserves the same key and
reviewed payload in memory; explicit retry and key lookup recover a committed
result. A fresh key must not be silently substituted for an uncertain intent.

MySQL deadlock/lock-timeout codes 1213/1205 retry at most three whole transaction
attempts, rolling back between attempts and checking fresh authorization/key
state. Exhaustion returns safe 503 `TRANSACTION_BUSY`; unrelated errors are
not automatically retried. POS consistency is synchronous and does not depend
on Redis/Celery, browser button disabling or an in-memory server lock.

## Returns and reconciliation

ADMIN can return all or part of a real current-store sale with a reason,
quantity, condition and explicit restock choice. Sale and old movement rows
remain unchanged. Cumulative returned quantities include both restocked and
nonrestocked returns, so damaged returns cannot later be returned again as
sellable goods. Original allocations are consumed in their recorded order.
Concurrent returns serialize and cannot exceed original quantities/value.

For each original line, the new cash refund is:

```text
round_half_up(original_line_total * cumulative_returned_units / sold_units, 2)
  - all_previous_refunds_for_that_line
```

This cumulative delta conserves the exact original cents across fractional
partial returns. A tiny partial return can legitimately have a zero-cent
refund while still consuming its quantity entitlement. A full return sums to
the exact original line total. This records a cash refund obligation/action;
it does not move money through a payment processor.

SELLABLE plus explicit restock is required for physical restoration. The
original product must remain active and the original batch unexpired with
valid capacity. Positive RETURN movements link exact original allocations.
DAMAGED/EXPIRED/OTHER nonrestock returns create financial/lineage evidence and
no inventory increase or fake movement. Ineligible physical restoration is
refused; the operator may explicitly choose appropriate nonrestock handling.
No replacement batch or physical quantity is invented.

The existing reconciliation sums every signed movement, including SALE and
RETURN, against remaining physical batches. Stock APIs, low/out-of-stock and
expiry alerts read those committed balances immediately. Old forecast and
assessment outputs are immutable snapshots; the UI refreshes live stock and
displays snapshot timestamps instead of rewriting model results.

## API, screens and permissions

All routes use current membership, private no-store responses and sanitized
domain errors. There is no client `store_id`, actor, role, price-total override
or allocation assignment. Missing/foreign IDs and another cashier's receipt
return indistinguishable 404. Missing authentication is 401, unauthorized
ADMIN operations 403, validation 422 and intent/stock/price conflicts 409.

```text
GET  /api/pos/catalog/search
POST /api/pos/sales/quote
POST /api/pos/sales
GET  /api/pos/sales
GET  /api/pos/sales/recover?idempotency_key=...
GET  /api/pos/sales/{sale_id}
GET  /api/pos/sales/{sale_id}/returns
POST /api/pos/sales/{sale_id}/returns
GET  /api/pos/summary
```

ADMIN and CASHIER may search, quote and complete cash sales. Cashiers read
only their own current-store history/receipt/linked returns. ADMIN reads all
current-store receipts and performs returns and observed POS summaries.
Pagination and sorting are bounded/allowlisted. The detailed request/response
contract is in [API documentation](api/README.md).

React JavaScript/JSX routes are `/app/pos`, `/app/pos/sales`,
`/app/pos/sales/:saleId` and ADMIN `/app/pos/summary`. The administrator return
dialog belongs to the originating receipt. Checkout provides dedicated
barcode/SKU Enter input, scoped exact lookup, manual product search, merged
cart lines, quantity/removal, fresh quote, cash/change and second confirmation.
Ambiguous scans require explicit selection, missing scans never create products,
empty scans are ignored and leading zeros stay strings. Accessible feedback,
focus recovery, keyboard use and responsive layouts reuse existing UI patterns.
Receipts use browser print styling; scanner SDKs, camera scanning, printer
drivers and hardware payment terminals are outside scope.

Sensitive cart/intent data and tokens remain in application memory. Logout,
store/session changes and permission changes clear private state/caches and
reject stale responses. Stock notices across tabs carry only store identity,
then invalidate scoped live queries; they do not transport tokens or receipts.

## Provenance, observed summaries and future merge policy

`historical_sales` remains `IMPORTED_HISTORY`, with its existing source-system,
invoice and line deduplication. POS items are `POS_LIVE` through their owning
sale, with immutable sale/item IDs and store-local event business dates. POS
does not copy rows into imported history, and imports never deduct physical
stock. Phase 6/7 history adapters do not silently begin training on POS data.

ADMIN summaries contain actual product/date units and value, gross sale value,
cash refund value and net values. Refund events belong to the return business
date; they do not rewrite the original sale date. A refund-only date can have
negative net value/units. Summary ranges cover at most 366 inclusive observed
store-local dates, and absent dates are omitted rather than filled with zeros.

Register-day close/evidence is deliberately not implemented. A trustworthy
future coverage record must explicitly establish open-day status, all tills
and every sales source, exclusions/stockouts and auditable corrections/reopen.
Observed sales are not latent demand. A future reviewed merge must reconcile
overlapping imported invoice/line identities against POS sale/line IDs; files
covering POS dates must never be blindly added. Sale date, refund date, source
coverage and register close/settlement are different facts. Automatic model
retraining or stockout-based causal demand correction remains separate work.

## Files

New backend/migration/verification source:

```text
python/alembic/versions/20261107_01_cash_pos_and_audited_returns.py
python/app/models/pos.py
python/app/schemas/pos.py
python/app/services/pos.py
python/app/api/routes/pos.py
python/tests/pos_helpers.py
python/tests/test_pos.py
python/tests/test_pos_concurrency.py
python/scripts/verify_pos_flow.py
docs/phase-8.md
```

Modified backend files, relative to `python/`:

```text
app/main.py
app/models/__init__.py
app/models/inventory.py
app/schemas/inventory.py
app/services/inventory.py
app/api/routes/inventory.py
tests/conftest.py
tests/test_schema.py
```

The test changes add the fixture plugin and expected new schema/FK assertions;
prior assertions and applied migrations are preserved. Inventory responses
expose POS lineage, ledger filters allow SALE/RETURN, and manual adjustments
reject direct compensation of POS movements in favor of audited returns.

New frontend files:

```text
frontend/src/api/pos.js
frontend/src/features/pos/cache.js
frontend/src/features/pos/decimal.js
frontend/src/features/pos/decimal.test.js
frontend/src/features/pos/PosCacheBoundary.jsx
frontend/src/features/pos/PosFlow.test.jsx
frontend/src/features/pos/PosReceipt.jsx
frontend/src/features/pos/PosReturnForm.jsx
frontend/src/features/pos/PosShared.jsx
frontend/src/features/pos/usePosWrite.js
frontend/src/store/usePosWorkspace.js
frontend/src/pages/PosPage.jsx
frontend/src/pages/PosSalesPage.jsx
frontend/src/pages/PosReceiptPage.jsx
frontend/src/pages/PosSummaryPage.jsx
```

Modified frontend files:

```text
frontend/README.md
frontend/src/App.jsx
frontend/src/routes/AppRoutes.jsx
frontend/src/layouts/AuthenticatedLayout.jsx
frontend/src/index.css
frontend/src/pages/InventoryPage.jsx
frontend/src/features/inventory/useInventoryWrite.js
frontend/src/features/catalog/useCatalogWrite.js
frontend/src/features/imports/useImportWrite.js
```

Other modified files:

```text
README.md
docs/api/README.md
docs/architecture/README.md
scripts/check_services.py
```

The health helper now honors `FRONTEND_PORT`/`BACKEND_PORT` and corresponding
CLI flags, validates port bounds and sends the actual browser origin for proxy
checks. This makes the documented 55173/18000 commands exercise the right
services and Node CORS policy. The inventory totals **25 new source/document
files and 21 modified files**. An unrelated change to existing `note.txt` was
observed after the baseline; that file was left untouched and is excluded.

Local generated evidence/helpers are Git-ignored under `data/processed/`:
the preflight snapshot, reviewed DDL, runtime process registry, service logs,
guarded restart helper, preservation audit and live verifier evidence. These
are local verification output, not required source or published credentials.

Phase 8 implementation required no dependency installation/update or
private-environment change. The later authorized local port settings are
recorded below. Existing environments, manifests, lockfiles, data, benchmark
artifacts, containers and named volumes are preserved.

## Reproducible Windows Git Bash commands

Reuse healthy existing containers and owned project processes. Check ownership
and free ports before starting a missing service. The following commands use
this host's approved private environment settings; portable source defaults
are preserved.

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

Start applications in separate VS Code Git Bash terminals:

```bash
# FastAPI; python/.env now persists the approved port 18000
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

```bash
# React; frontend/.env persists port 55173 and the API target on 18000
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev
```

```bash
# Existing integration-only Node service
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev
```

POS does not require an ML worker. Preserve an already-running worker and wait
for active jobs before stopping it. For explicitly requested Phase 6/7 work:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

Health and tests:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
BACKEND_PORT=18000 FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
curl --fail http://127.0.0.1:55173/api/health
curl --fail http://127.0.0.1:18000/docs
cd python
source .venv/Scripts/activate
P8_STAMP=$(date +%Y%m%d-%H%M%S)
P8_ROOT="$(cd .. && pwd -W)"
python -m pytest -q --basetemp="$P8_ROOT/data/processed/phase8-pytest-temp-$P8_STAMP" -o "cache_dir=$P8_ROOT/data/processed/phase8-pytest-cache-$P8_STAMP"
python -m ruff check app/models/pos.py app/schemas/pos.py app/services/pos.py app/api/routes/pos.py tests/pos_helpers.py tests/test_pos.py tests/test_pos_concurrency.py
cd ../frontend
npm test -- --maxWorkers=1
npm run build
npm run lint
npx --no-install eslint src/api/pos.js src/features/pos src/store/usePosWorkspace.js src/pages/PosPage.jsx src/pages/PosSalesPage.jsx src/pages/PosReceiptPage.jsx src/pages/PosSummaryPage.jsx src/App.jsx src/routes/AppRoutes.jsx src/layouts/AuthenticatedLayout.jsx src/pages/InventoryPage.jsx src/features/inventory/useInventoryWrite.js src/features/catalog/useCatalogWrite.js src/features/imports/useImportWrite.js
cd ../nodejs
npm test
```

Each pytest temporary path is new, project-owned generated output; never use
an existing user-data directory as `--basetemp`. The normal
`python -m pytest -q` works where system temporary/cache permissions allow it.
The development-only live verifier snapshots all thirty mapped business tables
at invocation, uses committed UUID-owned synthetic fixtures and runtime guarded
cleanup, and needs no private preflight baseline file. Run its restart mode in
an interactive terminal:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/verify_pos_flow.py --frontend-url http://127.0.0.1:55173 --pause-for-restart
```

At `RESTART_READY`, restart only this project's FastAPI in its own terminal
with the same `python -m app` command, then press Enter in the verifier.
Keep React's matching proxy and the existing infrastructure available. This is
a synthetic code-verification scenario, not a real-world pilot.

Stop foreground apps with Ctrl+C in their own terminals; wait for active ML
jobs before worker shutdown. Then, from the root:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

This preserves named volumes. Never add the volume-removal option or stop an
unrelated listener to make a development port available.

## Final verification and limits

The following checks actually completed:

- Final complete backend regression: **1,012 passed**, one existing
  Starlette/httpx deprecation warning, **384.72 seconds**, exit 0. This retains
  all 878 Phase 1-7 cases and adds 134 POS cases; none were skipped. The command
  used fresh project-owned ignored `phase8-full-temp-20261107a` and
  `phase8-full-cache-20261107a` paths for Windows permissions.
- Python dependency imports, mapper configuration, compilation and Ruff passed.
  New and modified Python source/tests, the live verifier, migration and health
  helper passed targeted lint. Alembic upgrade completed; `alembic current`
  reports **20261107_01 (head)** and `alembic check` reports **No new upgrade
  operations detected**.
- Existing Node regression: **8 passed**, no skips, **9,168.77 ms**. Node source
  and dependencies are unchanged. Final direct and origin-bearing Vite health
  checks each verified FastAPI, MySQL, Redis and Node with HTTP 200.
- Final `docker compose config --quiet` passed. Existing `mysql:8.4` and
  `redis:7.4-alpine` containers are healthy, bound only to loopback on 23306
  and 6379. Both original named volumes retain creation identity
  **2026-10-30T17:46:03Z**; no infrastructure recreation or volume deletion ran.

- Initial new POS/MySQL target: **124 passed**, 158.84 seconds. Additional
  retry/deadlock/overflow target: **6 passed**, 8.13 seconds. Four more raw scan
  boundary cases were then added for the complete final regression. No old
  assertion was removed or weakened. Targeted Ruff passed for new test/helper
  modules and the fixture-plugin registration.
- Real independent MySQL sessions exercise last-stock cashier races, identical
  and conflicting operation keys, checkout with Phase 4 DAMAGE/ADJUSTMENT_OUT,
  receipt and return-restock races, concurrent partial/refund cap enforcement,
  return replay, unique receipt numbers and cross-store scope. A deliberately
  opposed pair of actual InnoDB row locks produces a real **1213 deadlock**;
  checkout recovers with no partial financial/stock result. Separate controlled
  mid-write 1205/1213 cases prove whole-transaction rollback/retry; exhaustion
  stops at three attempts and unrelated operational errors are not retried.
  Multiline failure, exact FEFO allocations, expired-only refusal, expiry-today
  local date and reconciliation are exercised by the HTTP/MySQL API tests.
- Frontend full regression: **358 passed**, fifteen files, 177.69 seconds,
  preserving all 289 previous tests and adding 69 POS cases. The 69-case
  targeted run passed in 29.40 seconds. Production build passed, **2,901
  modules**, 4.49 seconds. Changed-file ESLint passed with zero errors/warnings.
- Whole-repository `npm run lint` was run and **fails with the same fifteen
  pre-existing diagnostics** in seven untouched files: `api/health.js` (five),
  `ProtectedRoute.jsx` (one), auth validation (two),
  `InventoryProductPicker.jsx` (one), `InventoryShared.jsx` (four),
  `LoginPage.jsx` (one) and `ReceiveStockPage.jsx` (one). A successful build is
  not represented as a successful global lint check.
- The actual HTTP verifier through **55173 -> 18000** exited **0** after a
  deliberate owned FastAPI restart. Evidence is retained locally at
  `data/processed/phase8-live-evidence-fb2c0a9d7e25459f9e7aaa64a8a6fe68.json`.
  Its four check groups, original-table comparisons and guarded cleanup passed.
  A final standalone-verifier run also snapshots all thirty current tables,
  removing a dependency on an ignored preflight file. One noninteractive
  invocation reached EOF at the restart prompt and exited 1 after safe cleanup;
  it was rerun with interactive stdin and a real API restart: **exit 0**, all
  thirty table snapshots unchanged and exact fixture cleanup successful.
  Final-source evidence:
  `data/processed/phase8-live-evidence-03b837532a484560920dd92daf3fc1a0.json`.

The live scenario created only a fresh explicitly synthetic UUID-owned store,
users and catalog, with stock received through real APIs: **50.000** in batch A
and **100.000** in batch B with different expiry dates. Cashier exact scanning
preserved leading zeros. A **60.000** unit sale at **PKR 2.00** consumed FEFO
**50.000 + 10.000**, totaling **120.00**, cash **200.00**, change **80.00**, and
left **90.000**. Identical replay stayed at 90.000; changed intent, cross-store
receipt and another cashier's private receipt were refused.

An explicitly SELLABLE ADMIN return of **10.000** refunded **20.00** and restored
physical stock to **100.000** with a positive linked RETURN movement. A damaged
**5.000** return refunded **10.00** without another stock movement or increase.
Two actual parallel **70.000** unit HTTP checkouts then returned **409/201**:
one sale, no oversell, leaving 30.000. A real Phase 4 DAMAGE adjustment of 5.000
left **25.000**, correctly LOW_STOCK. Reconciliation checked both batches with
zero discrepancy and no unbatched movement.

The actual POS-only daily summary was **2 sales, gross 260.00, refunds 30.00,
net 230.00**, sold units **130.000**, returned **15.000**, net **115.000**.
The frozen original checkout replay, current receipt/returns, exact stock and
summary survived the real API restart. All original twenty-four table counts
and original-column hashes matched during POS actions and after cleanup. Only
the exact captured synthetic records were removed; original user-imported
test/demo records were preserved. These are synthetic code-verification
results, not a successful real-world retail pilot.

The final comparison is saved at
`data/processed/phase8-final-preservation.json`. All **24 original table row
counts, original-column hashes and columns match** the current pre-Phase-8
baseline. The six new POS tables contain **zero rows** after fixture cleanup.
The only additive original-table columns are the two intended nullable ledger
allocation hooks. Existing original inventory, the 100 imported sales, staging
rows/errors, accounts and all five serving tables remain intact.

Of **320 baseline files**, none is missing and **298 remain byte-identical**.
The other 22 comprise the 21 intended Phase 8 changes and the unrelated
`note.txt` change above. At completion of the Phase 8 verification, all four
private `.env` files, five dependency
manifests/lockfiles, six prior migration files, seven existing ML artifact
files, eleven Node files and thirteen ML/worker source files match their hashes.
The original **22,416,355-byte** Kaggle ZIP is unchanged, SHA256
`12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
No original dataset, model version, release or forecast artifact was regenerated.

### Subsequent local port configuration: 2026-11-07

After the verification above, the owner explicitly authorized updating local
private environment files to resolve repeated Windows socket access errors.
`python/.env` now uses loopback host and `BACKEND_PORT=18000`, with frontend
origins including localhost and 127.0.0.1 on 55173. `frontend/.env` uses loopback
host, `FRONTEND_PORT=55173` and `FASTAPI_PROXY_TARGET=http://127.0.0.1:18000`.
`nodejs/.env` retains the original 5173 origins and includes the same 55173
origins. Credentials, database settings and Windows network settings were not
changed. These later authorized edits are separate from the historical file-hash
evidence above. Start FastAPI with plain `python -m app` in the existing virtual
environment and React/Node with plain `npm run dev` in their respective folders.

This follow-up was verified by launching plain `python -m app` without host or
port environment overrides. Development reload started on 127.0.0.1:18000;
direct FastAPI/MySQL/Redis checks and browser-origin Vite API/Node proxy checks
passed. The previous recorded background API and the temporary verification
launcher were stopped only after process-ownership checks. A final socket bind
confirmed port 18000 is free for the owner's Git Bash terminal. Local evidence
is `data/processed/local-env-port-fix-20261107.json`; no credentials are recorded.

The recorded verification Node/Vite background copies were subsequently handed
over too: exact recorded PID, executable, script path and creation-time checks
preceded stopping them. Socket binds confirmed ports 3001 and 55173 were free.
The owner's FastAPI on 18000 remained healthy and was not stopped. For an
existing Nodemon terminal waiting after `PORT_IN_USE`, enter `rs`; start Vite
with `npm run dev` from `frontend/`. Run only one instance per service.

The browser inventory was attempted and returned no apps/browsers, native pipe
unavailable (OS error 2) and browser-access host unavailable. No rendered visual
walkthrough is claimed. Component tests/build and HTTP/proxy checks are
independent evidence, not visual verification.

There is no card gateway, payment processor, offline sync, third-party POS,
tax filing/compliance claim, purchase order, cloud deployment, POS-source model
training, 14/30-day forecasting or automatic retraining. A recommended Phase 9
should separately review source coverage/reconciliation and any POS-to-forecast
adapter, or the next owner-prioritized business module. It is not started here.
