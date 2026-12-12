# Phase 5: validated data imports and historical sales

Implementation and verification: 2026-11-01 through 2026-11-02 (Asia/Karachi).

Phase 5 adds working ADMIN product, supplier and historical-sales CSV/XLSX
imports with durable two-stage review, mapping, validation, confirmation and
history. It preserves authentication, catalog and physical inventory workflows.
FastAPI remains the only owner of business-data writes; Express is unchanged.
Phase 6 preprocessing, training, forecasts and live POS sales have not started.

## Import workflow

1. Sign in to the current store as ADMIN and open `/app/imports`.
2. Choose products, suppliers or historical sales; download a demonstration CSV
   template if needed. Supply one stable source-system name for a real exporter.
3. Upload a supported file. The backend validates actual content and creates
   durable staging, original/normalized rows, errors and a preview revision.
   Catalog, categories, sales and physical inventory are unchanged at this stage.
4. Map alternate headers explicitly, choose existing-record policy, review date
   format, and optionally save the column/date mapping under a store-owned name.
5. Review paginated original and normalized values, create/update/skip counts,
   errors, duplicate warnings and unresolved rows. Filter all, valid, invalid,
   duplicates, unresolved or rejected rows. Source row numbering begins at 2.
6. Explicitly approve missing categories, map truly unknown sales identifiers
   to an existing current-store product, or reject a particular source row.
   Save and revalidate these choices before confirmation.
7. Confirm the reviewed saved revision in the confirmation dialog. The server
   locks, revalidates and commits chosen writes plus completed status atomically.
   An intervening change produces a new preview/revision and requires review.
8. Reopen saved history or status after navigation/restart. An uncertain request
   retries the same import/revision; completed replays do not duplicate writes.
   Cancel uncommitted staging when appropriate; completed records cannot be
   undone with cancellation.

Partial catalog import is off by default. Enabling it explicitly commits only
valid product/supplier rows in one transaction, retains excluded-row errors and
labels completion as partial. It never commits hidden per-row fragments.
Historical sales have no general partial switch: resolve every blocking error
or explicitly reject individual rows. Rejected rows remain visible and the
completed result truthfully reports skipped rows and partial completion.

Durable statuses are `UPLOADED`, `READY`, `COMPLETED`, `FAILED` and `CANCELLED`.
`VALIDATING` and `IMPORTING` are reserved synchronous states; importing occurs
inside the commit transaction. There is no asynchronous worker, scheduled import
or claimed background progress.

## Supported formats and validation

CSV must be comma-delimited UTF-8, optionally with BOM, and include one header
row plus nonempty data. Normal CSV quoting, commas and quoted newlines work.
Malformed quoting, inconsistent widths, duplicate/unsafe headers, invalid UTF-8,
control characters and renamed executable content are rejected.

XLSX must be a genuine OOXML workbook with one visible worksheet. Formulas,
error cells, macros, embeddings, external links, encrypted members, unsafe paths,
DTD/entities and unexpected worksheet structures are rejected. ZIP bounds are
1,000 members, 100 MiB expanded data and compression ratio at most 200. Streaming
XML preflight validates ordered physical row/cell coordinates and rejects
oversized or understated dimensions before OpenPyXL iterates. Missing dimension
hints use validated actual bounds. The selected worksheet part must match the
validated part, preventing alternate relationships from concealing rows.

Default file bounds are 50 MiB, 5,000 nonempty rows, 100 columns and 4,000
characters per cell. `IMPORT_MAX_BYTES` can be lowered up to a 50 MiB maximum;
`IMPORT_MAX_ROWS` accepts 1-10,000. An ASGI body guard counts streamed request
bytes before multipart parsing, including absent/forged Content-Length, with
1 MiB overhead allowance; the file is independently counted. One file and at
most three text fields are accepted. Temporary spools close after processing.
These synchronous bounds deliberately exclude large benchmark ingestion.

No raw file is retained, publicly served or written under its supplied filename.
Names with directory components are rejected. MySQL staging retains original
cell values, normalized values, mapping, errors and source provenance. No server
paths, SQL, credentials or stack traces are returned. Identifier text is parsed
explicitly rather than inferred by Pandas.

### Product catalog

Required fields: `sku,name,category,selling_price`.
Optional fields: `barcode,purchase_price,minimum_stock,unit,supplier,description`.
The downloadable standard template includes the requested product columns and
three clearly marked demonstration products.

Existing catalog validators/writers enforce store-local SKU/barcode uniqueness,
nonempty names, Decimal price/threshold bounds and category ownership. SKU is
trimmed and uppercased; barcode stays text with leading zeros. New products
default purchase price to `0.00`, minimum stock to `0.000`, unit to `unit` and
active state to true. Updates preserve inactive status and blank/unmapped
optional values, including existing barcode, purchase cost and description.

`skip` skips an existing SKU after validation; `update` explicitly changes
allowed fields; `reject` makes an existing record blocking. File duplicate keys
use actual MySQL collation weights, matching case/accent catalog constraints.
Missing categories remain unresolved until their exact displayed names are
approved; creation happens only during confirmation. Active product associations
must use an active current-store category. An optional supplier name must resolve
to one active current-store supplier. It is provenance only because Product has
no supplier link; imports create neither purchases nor supplier receipts.

Ownership and physical quantity columns, including `store_id`, `product_id`,
`category_id`, `supplier_id`, `current_stock`, `remaining_quantity`,
`received_quantity`, `opening_stock` and `stock_quantity`, are rejected. Initialize
stock through audited receiving/adjustments. No import overwrites batch balances.

### Suppliers

Required field: `name`. Optional fields: `phone,email,address`.
Names and email follow existing catalog validation; phone numbers remain strings
with leading zeros. Duplicate identity is the existing normalized
`(name,email,phone)` tuple within the store. Shared names with different contacts
remain allowed. `skip` skips exact duplicates; `reject` blocks them; `update`
selects an exact tuple or a unique same-name supplier. Ambiguous names or multiple
source rows updating the same supplier are rejected. Blank/unmapped optional
values preserve the existing contact information.

### Historical sales

Required fields: `date,invoice_number,line_number,quantity,unit_price` and at
least one mapped `sku` or `barcode`. Optional `discount` defaults to `0.00` and
`on_promotion` to false. Promotions accept `true/false/1/0`.

Dates use explicit ISO `YYYY-MM-DD` or selected DMY `DD/MM/YYYY`, within MySQL's
1000-01-01 to 9999-12-31 range. Calendar dates retain their original store-local
day without UTC shifts or ambiguous guessing. Quantity is positive
DECIMAL(14,3). Unit price and discount are nonnegative DECIMAL(12,2). Discount
is the entire line's monetary discount, bounded by quantity times unit price.
Exponents, nonfinite values, excess precision, negative values and overflow are
rejected. Numeric XLSX price/quantity cells are converted through decimal text;
SKU, barcode, invoice and phone cells must actually be text. Numeric formatting
cannot restore identifiers whose leading zeros were already lost.

Both supplied SKU and barcode must agree. One known and one unknown identifier
is blocking; correct the source or explicitly map only one identifier column.
When neither resolves, an ADMIN may associate that row with an existing
current-store product. A provided product mapping cannot contradict an already
known source identifier. Historical records may refer to inactive products.
Source errors are corrected by mapping/resolution or a corrected upload; there
is no arbitrary in-place cell editor.

File SHA-256 warnings are scoped to store/import type and link previous imports.
Sales also have the case-sensitive unique key
`(store_id,source_system,invoice_number,line_number)`. Invoice strings preserve
case and zeros; positive line numbers canonicalize (`001` and `1` are one line).
Identical source lines skip; changed values under the same key block rather
than overwrite. Overlapping files are protected even if their checksums differ.
Keep the source-system identifier stable for the same real exporter; changing
it changes the transaction namespace. Demo/benchmark data must remain separately
identified and cannot be represented as genuine store transactions.

Historical sales retain store/product/date/source kind/source system/import and
source row, plus exact quantity, money and promotion. They never create receipts,
batches, stock movements or physical-stock deductions. Future live POS history
must define provenance and deduplication before sources are combined.

## Database and transaction design

Additive Alembic revision `20261101_01` follows `20261031_01`. It creates five
tables and indexes only; the original eleven tables and applied migrations
remain unchanged. Total mapped tables: sixteen. Startup performs no DDL.

- `dataset_imports`: ownership/type/source/checksum, durable state, row counters,
  saved configuration, revision/preview hash, previous duplicate link, partial
  flag, warnings, safe failure summary, actor and timestamps.
- `dataset_import_rows`: source row number, original and normalized JSON,
  validation/action, errors and unresolved product/category information.
- `dataset_import_errors`: store/import/row/field/code and bounded safe message.
- `import_column_mappings`: store/type/name-scoped reusable column/date mapping
  templates and actor.
- `historical_sales`: store/product, analytical imported-history source kind,
  original date and transaction identity, exact Decimal measures, promotion and
  source import/row/hash.

Composite foreign keys enforce store ownership, database unique keys guard
deduplication and checks enforce numerical bounds. The migration refuses
unexpected pre-existing target tables; downgrade refuses populated import
tables. It is not a reset path.

Confirmation takes the store lock, import lock and current referenced-row reads,
revalidates the preview hash/revision, then commits selected catalog/history
writes and completion together. Existing catalog helpers defer commit only for
this shared transaction; ordinary catalog API behavior is unchanged. SQL failure
rolls back every business write. Safe FAILED recording rechecks the locked state
so it cannot overwrite a concurrent completion, cancellation or newer mapping.
Concurrent completed requests replay the winning result. These guarantees favor
correctness over maximum same-store write throughput.

## HTTP API and React routes

Every import and historical-summary endpoint requires an active current-store
ADMIN membership. CASHIER receives 403, missing authentication 401, and foreign
identifiers the same 404 as missing identifiers. Ownership is never accepted
from CSV or request bodies. Responses use `Cache-Control: no-store`.

- `POST /api/imports/upload` (multipart file/type/source, 201 staged detail).
- `GET /api/imports/limits` (actual bounds and canonical fields).
- `GET /api/imports` (paginated type/status-filtered history).
- `GET /api/imports/{id}` and `GET /api/imports/{id}/status`.
- `POST /api/imports/{id}/mapping` (full reviewed configuration replacement).
- `GET /api/imports/{id}/preview` (paginated original/normalized rows and filters).
- `GET /api/imports/{id}/errors` (paginated row-level errors).
- `POST /api/imports/{id}/confirm` (`{"revision": 2}`).
- `POST /api/imports/{id}/cancel`.
- `GET /api/imports/mapping-templates` (current-store/type templates).
- `GET /api/imports/templates/products`, `/suppliers` and `/sales` (proper-header
  demonstration CSVs with `X-Sample-Data: demonstration-only`).
- `GET /api/imports/summary` (real completed/failure/history counters).
- `GET /api/historical-sales/summary` (observed daily aggregates).

The template URLs share one parameterized route: there are 14 OpenAPI operations
in this module, or 16 URLs when the three template variants are expanded.
Pagination defaults to 20, maximum 100 rows per page. Full payloads, counters,
status meanings and HTTP errors are in the [API contract](api/README.md).

ADMIN routes are `/app/imports`, `/app/imports/products`,
`/app/imports/suppliers`, `/app/imports/sales`, `/app/imports/history` and
`/app/imports/:importId`. The responsive interface reuses Axios, React Query,
Zustand auth, React Hook Form/Zod, Tailwind, Sonner and Lucide. It shows actual
HTTP loading/errors, duplicate/partial warnings, mapping, paginated previews,
category/product resolution, cancellation and completed summaries. Requests are
session/store scoped; delayed responses cannot refill another session's cache.
Unsaved mapping drafts disable confirmation. The dialog freezes the exact
reviewed revision; timeout retries preserve import ID/revision.

The dashboard keeps existing catalog/inventory metrics and adds completed-import
count, most recent completion, historical-sales record count and failed imports.
Recharts plots observed daily units with an accessible value table and an empty
state when no history exists. The read-only summary supports product/date filters,
defaults to 90 days ending on the latest matching sale, and caps explicit ranges
at 366 inclusive days. Quantity/money totals remain decimal strings; no missing
dates are fabricated or filled with zeros, and no forecast/profit is invented.

## Files created and modified

New backend/schema files:

- `python/app/models/imports.py`
- `python/app/schemas/imports.py`
- `python/app/services/imports.py`
- `python/app/services/import_files.py`
- `python/app/core/import_body_limit.py`
- `python/app/api/routes/imports.py`
- `python/alembic/versions/20261101_01_persistent_imports_and_historical_sales.py`
- `python/tests/test_imports.py`
- `python/scripts/verify_import_flow.py`
- `python/scripts/inspect_favorita.py`

Modified backend files:

- `python/app/models/__init__.py` (new model exports).
- `python/app/services/catalog.py` (optional deferred commit for shared atomic
  import transactions; existing API defaults preserved).
- `python/app/core/config.py` and `python/.env.example` (bounded import settings).
- `python/app/main.py` (import router, safe errors, body guard, version 0.5.0).
- `python/tests/test_schema.py` (five additive expected tables).
- `python/scripts/verify_auth_flow.py` (reusable raw multipart response/request
  support; existing JSON helper defaults preserved).

New frontend files:

- `frontend/src/api/imports.js`
- `frontend/src/features/imports/validation.js`
- `frontend/src/features/imports/validation.test.js`
- `frontend/src/features/imports/useImportWrite.js`
- `frontend/src/features/imports/ImportShared.jsx`
- `frontend/src/features/imports/ImportMapping.jsx`
- `frontend/src/features/imports/ImportPreview.jsx`
- `frontend/src/features/imports/ImportSummary.jsx`
- `frontend/src/features/imports/ImportFlow.test.jsx`
- `frontend/src/pages/ImportsPage.jsx`
- `frontend/src/pages/ImportDetailPage.jsx`

Modified frontend files:

- `frontend/src/routes/AppRoutes.jsx`
- `frontend/src/layouts/AuthenticatedLayout.jsx`
- `frontend/src/pages/DashboardPage.jsx`
- `frontend/src/features/auth/AuthFlow.test.jsx`
- `frontend/src/features/catalog/CatalogFlow.test.jsx`
- `frontend/src/features/inventory/InventoryFlow.test.jsx`
- `frontend/README.md`

New sample/document files:

- `data/sample/imports/products.csv`
- `data/sample/imports/suppliers.csv`
- `data/sample/imports/sales.csv`
- `data/sample/imports/README.md`
- `docs/datasets/favorita.md`
- `docs/phase-5.md`

Modified documentation: root `README.md`, `docs/api/README.md` and
`docs/architecture/README.md`. No dependencies were installed or updated in
Phase 5. Existing manifests, lockfiles, environments, private credentials,
Express implementation and older migrations are preserved.

## Verification results

The pre-change backend baseline was **338 passed**. Final parser/backend tests
and real HTTP/MySQL import verification have completed.

- Backend final full run: **527 passed, 0 skipped**, 217.15 seconds. This retains
  all 338 prior tests and adds 189 Phase 5 cases. One existing Starlette/httpx
  deprecation warning remains; it is unrelated to import behavior.
- Frontend: **193 passed**, 10 test files, 64.97 seconds; includes prior regression
  and import/aggregate/permission/error/retry coverage.
- Node.js unchanged regression: **8 passed**.
- React production build: **passed**, no build warnings reported.
- Targeted frontend ESLint and backend Ruff: passed on reviewed changed files.
  Ruff was run from `python/` so the project's import context was applied.
- Additive migration: `alembic current` reports **20261101_01 (head)**;
  `alembic check` reports **No new upgrade operations detected**.
- Live imports through Vite on 55173: **passed**, including real MySQL
  product/supplier/history persistence, repeat/overlap protection, permissions,
  a real Phase 4 receipt and unchanged physical stock.
- Actual FastAPI restart: **passed**. The old verified project launcher was
  stopped, a new process reached HTTP 200, and the paused live verifier checked
  identical persisted history/status/aggregates, completed-confirm replay and
  the unchanged `10.000` stock balance. Its UUID-owned fixtures were cleaned up.
- Direct FastAPI, MySQL, Redis and Express health checks: HTTP 200. Existing
  persistent MySQL/Redis volumes were reused. Both Compose services are healthy;
  original named-volume creation timestamps remain 2026-10-30T17:46:03Z.
- Vite entry HTML and all four proxy health routes on 55173: **HTTP 200**, with
  verified FastAPI/MySQL/Redis/Express response identities.
- Browser UI automation: unavailable because the native application inventory
  failed with an unavailable native pipe. The final surface inventory also
  returned no apps/browsers and reported an unavailable browser access host.
  A real browser walkthrough is not claimed; HTTP proxy verification and
  frontend rendering tests are separate.
- Default Vite port 5173 could not bind (`EACCES`): read-only Windows inspection
  confirmed a reserved TCP range 5141-5240. Live verification explicitly uses
  temporary port **55173**. The default 5173, private environment files and system
  network configuration remain unchanged. See the exact alternate commands below.
- Prior live authentication, catalog and inventory regression helpers through
  55173: **all passed**, each followed by its own guarded fixture cleanup.
- Final live import verifier: **exit 0**. Final database counts are the original
  one store, one user and one membership; catalog, inventory, import and historical
  tables contain zero rows after fixture cleanup. There are sixteen mapped tables
  plus Alembic's version table, seventeen physical tables total.
- Existing Favorita archive: final size/checksum matched the inspected original.
- Configured-secret scan across 200 source, documentation, build and log files:
  **zero matches**. No secret values were displayed.

Backend coverage includes all 35 requested test areas plus malformed files,
unsafe XLSX/ZIP/XML structures, body limits, sparse updates, actual MySQL
collation keys, stale previews, failed-write rollback, failure-recorder races,
same-import concurrent confirmation and overlapping concurrent imports.
Frontend tests exercise upload/type/template/mapping/preview/errors/confirm/
cancel/history/partial/duplicate states, session/store/role boundaries and real
aggregate response rendering. Test mocks exist in tests only; application
statistics are fetched from the backend.

### Live import outcomes

The development-only verifier used generated credentials and separate temporary
stores, then removed only its proven-owned rows. It imported two suppliers and
three products through actual multipart requests, checked that preview did not
create catalog records, explicitly approved categories, confirmed catalog writes,
and verified phone/barcode leading zeros and exact persisted Decimal values.
An alternate-header product update changed the selling price while retaining
its existing purchase cost and barcode. A real XLSX supplier upload safely
skipped the two existing suppliers.

Three historical lines persisted as three analytical records, `6.000` units and
`1530.00` total sales. Uploading the same file again produced a previous-import
warning and three duplicate skips. An overlapping file skipped its known line
and created only one new line, yielding four records, `7.000` units and
`3180.00` total sales. A changed value under an existing transaction key remained
a blocking conflict and was cancelled. Confirmation replay created no rows.

A genuine Phase 4 receipt initialized `10.000` units and one movement. Importing
analytical sales left that balance and movement count unchanged. CASHIER upload,
read and confirmation were denied; Store B could not access Store A detail,
mapping, preview, confirmation or analytical summary. Store B's own summary was
empty. Saved preview/history/aggregates survived the actual FastAPI restart.

An earlier interrupted verifier invocation left only its disposable fixtures.
Cleanup verified exact IDs, UUID store codes, generated emails, source namespace,
catalog names/SKUs, receipt/movement identities and membership ownership before
removing those two stores, two users and eight imports. A comparison confirmed
that all unrelated rows were unchanged. The complete rerun also cleaned only its
own fixtures. No original account, credential, catalog/inventory data or volume
was reset to make verification pass.

## Exact Git Bash development and verification commands

Reuse healthy existing services. Do not stop another project's process or run
the infrastructure bind check against this project's already-published ports.
Preserve existing `.env` files; the setup helper creates/appends missing settings
without replacing credentials. No new dependency installation is required.

Terminal 1, infrastructure and schema:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/setup_env.py
# Run the bind check only before starting infrastructure that is currently stopped:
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

Only initialize an account if needed; existing users retain their credentials:

```bash
python scripts/create_initial_admin.py
```

Terminal 2, FastAPI:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

Terminal 3, Express:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev
```

Terminal 4, React:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev
```

Addresses: React <http://localhost:5173>, import management
<http://localhost:5173/app/imports>, Swagger <http://localhost:8000/docs>,
Express <http://localhost:3001/health>. MySQL publishes only
`127.0.0.1:23306` to container 3306; Redis only `127.0.0.1:6379`. Vite proxies
`/api` to 8000 and rewrites `/integrations` to Express 3001.

On the current verification host, Windows reserves port 5173. Use this explicit
temporary override in terminal 4 while that reservation exists:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
FRONTEND_PORT=55173 npm run dev
```

The resulting local URLs are <http://localhost:55173> and
<http://localhost:55173/app/imports>. This does not change the project's default
or edit `.env`. It avoids the reserved range without changing system settings.
Reuse the running instance; Vite never silently selects a different port.

With all services running, use a separate terminal:

The plain live-helper and `--via-frontend` commands below target the normal
5173 configuration. Use the alternate-port commands that follow when running
the current host's explicit 55173 override; unit tests/build/Alembic commands
do not depend on Vite's port.

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/check_services.py
./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
cd python
source .venv/Scripts/activate
python -m pytest -q
python scripts/verify_auth_flow.py
python scripts/verify_catalog_flow.py
python scripts/verify_inventory_flow.py
python scripts/verify_import_flow.py
python -m alembic current
python -m alembic check
python scripts/inspect_favorita.py
cd ../nodejs
npm test
cd ../frontend
npm test
npm run build
```

For HTTP proxy checks on alternate port 55173, from Git Bash:

```bash
curl --fail http://127.0.0.1:55173/api/health
curl --fail http://127.0.0.1:55173/api/health/database
curl --fail http://127.0.0.1:55173/api/health/redis
curl --fail http://127.0.0.1:55173/integrations/health
```

To run the three prior live regression helpers on that port, from `python/`
with the existing virtual environment active:

```bash
for verifier in verify_auth_flow verify_catalog_flow verify_inventory_flow; do
  python -c "import importlib, sys; sys.path.insert(0, 'scripts'); import verify_auth_flow; verify_auth_flow.BASE_URL = 'http://127.0.0.1:55173'; raise SystemExit(importlib.import_module(sys.argv[1]).main())" "$verifier" || break
done
```

For a durable restart check, replace the plain import verifier command with:

```bash
python scripts/verify_import_flow.py --pause-for-restart
```

When validating through the explicit alternate port, use the following runtime
override from `python/` instead. It changes only the helper process's HTTP base
URL, preserving source code and environment files:

```bash
python -c "import sys; sys.path.insert(0, 'scripts'); import verify_auth_flow; verify_auth_flow.BASE_URL = 'http://127.0.0.1:55173'; import verify_import_flow; raise SystemExit(verify_import_flow.main())" --pause-for-restart
```

Wait for `RESTART_READY`. In the FastAPI terminal press Ctrl+C and restart
`python -m app`; wait for `/api/health` to return 200. Press Enter in the verifier
terminal. It checks identical committed history/summary after restart, confirms
completed replay and unchanged stock, then removes only its UUID-owned fixtures.
The helper keeps its generated credentials in memory and does not print them.
Never stop unrelated processes to perform this check.

For browser review, sign in to an ADMIN account and inspect the Data Imports
pages, real history and dashboard empty/data state. Downloaded templates are
demonstrations, and confirming them in a normal store creates real catalog or
analytical rows; use an isolated test store for sample imports. A browser reload
requires sign-in again because tokens stay in memory; saved staging/history
remain in MySQL. Verify CASHIER denial using its existing account.

Stop React, Express and FastAPI with Ctrl+C in their terminals, then:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

Named volumes remain intact. Never use the volume-removal flag or remove other
projects' containers. `deactivate` exits the Python virtual environment.

## Favorita archive and remaining limits

The existing `../store-sales-time-series-forecasting.zip` was inspected read-only:
22,416,355 bytes, SHA-256
`12e9c1dc4833cc804b3ff1515bd7b688f45fd8216fb2b340525036b006d625be`.
Its `train.csv` is store/family/date sales, with no product SKU, barcode,
invoice line, price or physical receipt. It cannot become fabricated SKU-level
transactions. [The dataset document](datasets/favorita.md) records every observed
member/schema and an isolated ignored benchmark staging plan. The helper uses
bounded reads; nothing is extracted, moved, imported or trained.

Imports are synchronous and bounded; there is no resumable large-file worker,
chunk-progress service, raw-file download or in-place source-cell editor.
Product supplier text validates provenance without adding a new association to
the existing Product model. Browser product resolution choices are searchable
and bounded to 100 matching records per search. Decimal chart values are
converted only for plotting observed quantities; authoritative totals and money
remain exact strings. Vite's proxy is development-only, and this phase does not
deploy a production reverse proxy.

Recommended Phase 6 scope: implement isolated Favorita preprocessing with an
immutable manifest, explicit dtypes and chronological train/validation/test
boundaries; define separate store-specific SKU training inputs from provenanced
history; evaluate missingness and leakage before features or model training.
Keep benchmark and operational data separate. Phase 6 has not been started.
