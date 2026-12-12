# Phase 4: transactional grocery inventory

Verification date: 2026-10-31 (Asia/Karachi).

Phase 4 implements real stock receiving, batch balances, manual adjustments,
damage/disposal, expiry and low-stock alerts, immutable movement history,
reconciliation and React inventory pages. It builds on the existing project,
authentication, catalog and database. Phase 5 has not started.

## Inventory architecture and rules

FastAPI alone owns inventory writes. `inventory_batches` stores efficient
physical balances; `stock_movements` explains every change with a signed Decimal
quantity, type, store, product, batch, business reference, actor and timestamp.
Three additive document tables preserve receipt costs, intent keys, reasons and
display snapshots. Express remains unchanged and contains no inventory logic.

Receiving accepts an active current-store supplier and 1-100 validated lines for
active products. Each line creates a separate physical batch, receipt item and
positive RECEIPT movement. The entire delivery commits or rolls back as one
MySQL transaction. Repeated products require different batch/expiry combinations
within a receipt. Batch IDs are authoritative: a delivery never silently merges
with an earlier batch, even if its printed number is repeated. Missing numbers
become `REC-<receipt-id>-<line-number>`.

Unit purchase costs are immutable receipt-line values, separate from catalog
prices. Costs use Decimal/DECIMAL(12,2); quantities use DECIMAL(14,3). Requests
accept decimal strings or whole JSON integers and reject floats, nonfinite
values, excess precision and overflow. Responses retain exact decimal strings.
Receipt totals multiply quantity by unit cost, round each line half-up to two
decimals, then sum. React uses matching BigInt calculations, without floating
point financial arithmetic.

Every receipt and adjustment has a required per-store, case-sensitive idempotency
key backed by a MySQL unique constraint. The normalized payload hash ignores the
key and receipt line order. Identical retries return the original document and
children; changed payloads with the same key return 409. Supplier/product/actor
display snapshots preserve replay values after later catalog edits. Writes lock
the store row first, then affected products/batches. Replay children use current
locking reads so an earlier REPEATABLE READ authentication snapshot cannot hide
the winning request's records. Store serialization favors correctness over
maximum write throughput at this stage.

Adjustment types are `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`, `DAMAGE`, and
`EXPIRY_DISPOSAL`. All require ADMIN, a nonzero quantity, a reason and UI
confirmation. Deductions lock an explicitly owned batch or allocate physical
FEFO: dated batches first, earliest expiry, then ID; no-expiry batches last.
Physical count/damage deductions may include expired goods; disposal selects
only expired balances. Insufficient eligible stock rejects the complete request.
Batch balances never become negative.

Positive adjustments create a new traceable adjustment-origin batch with no
supplier or invented purchase cost. A missing number becomes `ADJ-<id>`.
Original batch received quantities are never rewritten. Each affected batch gets
an associated signed movement. There are no normal APIs to edit/delete receipts,
adjustments, batches or movement history. A correction is a new compensating
adjustment referencing one original movement, exactly reversing its quantity.
One original movement has at most one direct correction. Positive compensation
inherits its original batch expiry; a conflicting expiry is rejected. Negative
compensation selects the original batch and still requires available stock.

## Stock, expiry and alerts

- On hand is the sum of remaining physical batch quantities.
- Expired stock is the remaining quantity whose expiry date is before the
  store's current local date. Store timezone defaults to Asia/Karachi.
- Sellable stock is on hand minus expired. Expiry today is still sellable;
  undated batches remain eligible. No reservations are fabricated.
- Low stock means sellable <= product minimum stock, including zero.
- Out of stock means sellable equals zero.
- A product with no batches has zero quantities and `NOT_INITIALIZED`, while its
  low/out flags still reflect zero availability. No opening inventory is invented.

Grouped SQL computes stock without one query per product. Physical summary
totals include remaining batches of inactive products; low/out product counts
cover active products. Inactive products may have stock deducted/disposed, but
cannot receive new supplier stock or positive adjustments.

Expiry labels are EXPIRED, EXPIRING_3_DAYS (today through day 3), EXPIRING_7_DAYS
(days 4-7), EXPIRING_30_DAYS (days 8-30), FRESH, and NO_EXPIRY. Alert windows
"within 3/7/30 days" are cumulative and include today; expired goods are separate.
Only positive remaining balances count in expiry alerts. The summary's expiring
count uses the 30-day window. Recently received units use the rolling last seven
days. Calendar changes never delete or deduct stock automatically.

The reusable allocation planner defaults to sellable FEFO, excludes expired
balances, validates Decimal precision/range and does not change data. Future
mutations must hold a transaction and product/batch locks. No sales are implemented.
Reconciliation reports differences between each physical batch and its summed
movement history, plus unbatched movements; it never repairs discrepancies.

## HTTP API and permissions

All routes use the existing JWT/current-membership dependencies and derive store
scope on the server. Related suppliers/products/batches must belong to that store.
Foreign record IDs use the same 404 as missing records; request bodies reject
arbitrary `store_id`. SQL errors and credentials are never returned to clients.

Implemented operations:

- POST and GET `/api/inventory/receipts`.
- GET `/api/inventory/receipts/{receipt_id}`.
- GET `/api/inventory/stock`.
- GET `/api/inventory/products/{product_id}/stock`.
- GET `/api/inventory/products/{product_id}/batches`.
- GET `/api/inventory/batches`.
- GET `/api/inventory/movements`.
- POST `/api/inventory/adjustments`.
- GET `/api/inventory/adjustments/{adjustment_id}`.
- GET `/api/inventory/alerts`.
- GET `/api/inventory/summary`.
- GET `/api/inventory/reconciliation`.

These are 13 operations across 12 paths. Lists follow existing items/page/
page_size/total/total_pages conventions, default to 20 rows and cap at 100. Search
uses escaped literal matches, sorting is allowlisted with stable ID tie-breakers,
and count queries retain store scope. Movement filters include product, batch,
type, actor and store-local inclusive date ranges. Full request/response fields,
filters, sorting choices and examples are in [API contracts](api/README.md).

ADMIN can access every operation. CASHIER can read active-product stock and
product-scoped batches, with supplier details hidden. Cashier cannot receive,
adjust, dispose, read supplier receipts/audit/summary/alerts, or reconcile. React
management buttons and routes follow these permissions; server checks remain
authoritative. Existing catalog/authentication APIs remain available.

## React integration

- `/app/inventory`: physical/sellable totals, low/out/expiry counts, product stock,
  recent movements and an explicit read-only reconciliation check for ADMIN.
- `/app/inventory/receive`: supplier selection, searchable products, multiple
  delivery lines, validation, exact cost preview and confirmation.
- `/app/inventory/batches`: product-specific or ADMIN store-wide batches, original
  and remaining quantities, expiry dates/status and disposal/adjustment links.
- `/app/inventory/receipts`: immutable receipt history and line details.
- `/app/inventory/movements`: filtered/paginated immutable audit history.
- `/app/inventory/adjustments`: reasoned count changes, damage, disposal and
  optional original-movement correction references with confirmation.
- `/app/inventory/alerts`: low/out stock, expired, cumulative 3/7/30-day expiry and
  no-expiry views.

The existing dashboard keeps Phase 3 active catalog counts and adds real inventory
metrics. Products show actual inventory state and links to stock, batches,
receiving and movements. Existing category/supplier/user/profile/status pages,
login and logout remain intact. There is no editable product current-stock field.

All pages reuse the existing Axios client, Zustand session, React Query, React
Hook Form/Zod, Tailwind, Lucide, Sonner and modal components. Query keys include
session/store. Successful operations invalidate related inventory/catalog/dashboard
queries without a full reload. Pending work is aborted on navigation and stale
responses cannot refill a later session's cache or announce success.

Receiving/adjustment intents retain their normalized payload and UUID key across
navigation/retries in the same login. Uncertain transport/server results freeze
that intent for safe replay. A definitive insufficient-stock rejection allows
editing and creating a corrected intent. Logout/session changes clear intents.
Intent storage is memory-only: after reload/sign-out, inspect document/movement
history before entering the same operation again.

## Additive database migration

Applied revision: `20261031_01`, following unmodified `20261030_01`.

New tables only:

- `stock_receipts`: store/supplier, supplier name/invoice snapshot, received/created
  timestamps, creating user/name snapshot, idempotency key and normalized payload
  hash. Unique `(store_id, idempotency_key)` and `(id, store_id)` keys.
- `stock_receipt_items`: store/receipt/product/batch references; product name/SKU,
  batch number, expiry, received quantity and purchase cost snapshots. Each batch
  belongs to at most one receipt line; quantity/cost checks enforce valid values.
- `stock_adjustments`: store/product/optional batch, type/signed quantity, reason,
  optional reference note, batch/expiry and product/SKU snapshots, optional original
  movement reference, creating user/name, timestamps, idempotency key and hash.
  Store/key and store/original-correction uniqueness and type/direction checks.

Composite foreign keys enforce store/product/batch and actor-membership ownership;
deletes are RESTRICT. Indexes support store dates, product/batch, supplier and
actor lookups. All new tables use InnoDB/utf8mb4. No columns or constraints of the
original eight tables changed. Migration review confirmed additive CREATE/index
operations only before applying it to the existing database. Its preflight stops
on unexpected existing document tables; downgrade refuses populated documents.
No database reset, volume removal, `create_all()` or automatic startup migration
was used. No dependencies or environment files needed changes.

## Verification commands and results

Use Git Bash with the existing virtual environment. Start/reuse infrastructure
and the three application services using [README commands](../README.md).

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
python -m pytest -q
python scripts/verify_auth_flow.py
python scripts/verify_catalog_flow.py
python scripts/verify_inventory_flow.py

cd ../frontend
npm test -- --maxWorkers=1
npm run build

cd ../nodejs
npm test

cd ..
./python/.venv/Scripts/python.exe scripts/check_services.py
./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
docker compose config --quiet
docker compose ps
```

Preflight was executed before implementation: backend **216 passed**, Node **8
passed**, MySQL SELECT 1/Redis PING/direct and Vite health checks passed. The
unchanged frontend first had two initial-render timeouts under parallel load;
rerunning with one worker passed all **92** tests before UI edits.

Final results:

- Backend full suite: **338 passed**, zero failures/skips, 240.87 seconds. This
  includes all 216 existing cases plus 122 inventory cases. One existing
  Starlette/httpx deprecation warning remains.
- Six real independent-transaction MySQL concurrency cases passed: concurrent
  same-key receipts/adjustments return exact original children, changed-payload
  key conflicts do not write duplicates, and competing deductions cannot
  overdraw or lose updates.
- The final run includes a forced second-line CHECK failure: earlier line/batch
  writes rolled back completely, and a following valid receipt succeeded. Three
  extreme date-filter cases returned safe 422 responses and subsequent reads
  succeeded, covering timezone-conversion underflow and end-date overflow.
- Targeted Ruff checks on new/changed backend source and tests, new migration,
  and the live verification script passed.
- Frontend full suite: **145 passed in 8 files**, 106.49 seconds, including all
  92 previous tests and 53 new cases (32 UI flows and 21 arithmetic/validation
  cases). Coverage includes multi-line receipts, exact previews, stable retry
  keys after ambiguous outcomes/navigation, double-confirm prevention, failed
  adjustments returning to edit, role downgrade cache isolation, stale session
  responses, direct batch links, loading/errors and data refresh.
- React production build: **passed**, no warnings, 2,286 transformed modules.
- Node regression: **8 passed**, zero failures/skips; Node source/dependencies
  unchanged.
- Live auth, catalog and inventory scripts: **passed** through actual Vite HTTP
  requests, FastAPI and committed MySQL records. Inventory passed again after
  hardening cleanup ownership guards.
- Alembic current: **20261031_01 (head)**; `alembic check`: **No new upgrade
  operations detected**.
- Final direct and Vite-proxied FastAPI/MySQL/Redis/Express health checks passed.
  React and Express remained running; FastAPI was reloaded with final version
  0.4.0. Compose validation passed. MySQL and Redis are healthy on loopback ports
  23306 and 6379; both original named volumes retain creation timestamp
  `2026-10-30T17:46:03Z`.
- Preservation checks confirmed all original row checksums and original column
  definitions match pre-implementation snapshots. After temporary cleanup, the
  original one store, one user and one membership remain, with zero catalog,
  batch, movement, receipt/item and adjustment fixture rows. Environment and
  dependency files were unchanged. A scan of 180 source/documentation/build/log
  files found no configured database password or JWT signing secret outside
  private environment files.

The live Phase 4 scenario received Milk Batch A 50 and Batch B 100, verified 150
on hand, recorded damage -5, and verified 145. Exact receipt/adjustment retries
did not increase or deduct stock again; a changed payload/key conflict returned
409. Additional multi-line Bread batches verified yesterday-expired exclusion,
expiry-today eligibility, real alerts and explicit expiry disposal. Reconciliation
remained consistent. Cashier writes and foreign-store access were rejected.
Existing product editing and separate auth/catalog regressions also passed.

Temporary records used UUID-owned stores/accounts and exact tracked IDs. The live
script refuses nondevelopment/optimized execution, validates ownership with
explicit runtime guards, checks for unexpected related records, and removes only
its own disposable fixture rows in FK order. Unsafe/uncertain cleanup stops and
preserves records for review. Normal application audit APIs remain append-only.

## Verification limits and future work

Browser automation was attempted, but the Computer Use native pipe and browser
access host were unavailable. No browser click-through or visual screenshot
verification is claimed. React component tests, bundle build and real HTTP
integration provide the executed verification. Existing whole-project lint
diagnostics from earlier phases are outside this change; no unrelated lint
refactor was performed.

This remains a local development deployment. JWTs and pending intents are
memory-only, with no token refresh/revocation or durable browser drafts. Server
idempotency remains persistent when the original key is reused. Supplier invoice
numbers are references, not unique duplicate-delivery identifiers. Operators must
review history before submitting an uncertain delivery under a new intent.

Reconciliation reports discrepancies and does not automatically overwrite them.
Application APIs preserve audit records; database operators still have direct
SQL authority and must not bypass these workflows. Quantities across different
product units are combined as a raw operational total, not a normalized weight
or financial valuation. No inventory value, sales/profit or forecast is fabricated.

Recommended Phase 5: agree the store-scoped sales/POS transaction contract, then
implement atomic sellable FEFO deductions, immutable sale references and
idempotency/concurrency/isolation tests. Sales, returns, checkout, invoices,
purchase orders, CSV import, forecasting, jobs, WebSockets, hardware and external
integrations have not been implemented in Phase 4.

## Complete file inventory

### Created (22)

- `docs/phase-4.md`
- `frontend/src/api/inventory.js`
- `frontend/src/features/inventory/InventoryFlow.test.jsx`
- `frontend/src/features/inventory/InventoryProductPicker.jsx`
- `frontend/src/features/inventory/InventoryShared.jsx`
- `frontend/src/features/inventory/InventorySummary.jsx`
- `frontend/src/features/inventory/ProductStock.jsx`
- `frontend/src/features/inventory/decimal.js`
- `frontend/src/features/inventory/useInventoryWrite.js`
- `frontend/src/features/inventory/validation.js`
- `frontend/src/features/inventory/validation.test.js`
- `frontend/src/pages/InventoryPage.jsx`
- `frontend/src/pages/ReceiveStockPage.jsx`
- `frontend/src/pages/StockAdjustmentPage.jsx`
- `frontend/src/store/useInventoryIntents.js`
- `python/alembic/versions/20261031_01_inventory_receipts_and_adjustments.py`
- `python/app/api/routes/inventory.py`
- `python/app/models/receiving.py`
- `python/app/schemas/inventory.py`
- `python/app/services/inventory.py`
- `python/scripts/verify_inventory_flow.py`
- `python/tests/test_inventory.py`

### Modified (15)

- `README.md`
- `docs/api/README.md`
- `docs/architecture/README.md`
- `frontend/README.md`
- `frontend/src/features/auth/AuthFlow.test.jsx`
- `frontend/src/features/catalog/CatalogDialog.jsx`
- `frontend/src/features/catalog/CatalogFlow.test.jsx`
- `frontend/src/features/catalog/useCatalogWrite.js`
- `frontend/src/layouts/AuthenticatedLayout.jsx`
- `frontend/src/pages/CatalogPage.jsx`
- `frontend/src/pages/DashboardPage.jsx`
- `frontend/src/routes/AppRoutes.jsx`
- `python/app/main.py`
- `python/app/models/__init__.py`
- `python/tests/test_schema.py`

No existing file was deleted. Ignored runtime logs, build output and caches are
excluded. File checksums confirmed that environment files/templates, requirements,
package manifests/lockfiles, Node files, original model definitions and the
applied `20261030_01` migration remain unchanged. The existing Kaggle archive
remains in its original parent-workspace location (22,416,355 bytes).
