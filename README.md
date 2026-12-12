# SmartStock AI

Grocery Inventory & AI Demand Forecasting Platform.

Phase 10 adds the explicitly approved `reviewed_sales` evaluation origin beside
legacy imported history. ADMIN reviews bounded multi-month source provenance,
coverage, duplicate decisions and historical SKU/unit evidence before separately
approving a dataset and requesting the existing CPU evaluation pipeline. Missing
dates remain unknown, and TEST/UNVERIFIED sources cannot enter real training.
Reviewed-origin models stay inactive; their operational release/activation path
is explicitly unsupported. Existing cash POS/FEFO, imports, inventory, legacy
store-history forecasts and inactive public Favorita benchmarks remain separate.

See [Phase 10 verification and handoff](docs/phase-10.md),
[Phase 9 source quality](docs/phase-9.md),
[Phase 8 cash POS](docs/phase-8.md),
[Phase 7 reviewed forecasting](docs/phase-7.md),
[Phase 6 experiments](docs/phase-6.md),
[Phase 5 imports](docs/phase-5.md),
[Phase 4 inventory](docs/phase-4.md),
[Phase 3 catalog management](docs/phase-3.md),
[Phase 2 authentication](docs/phase-2.md), and the [API contracts](docs/api/README.md).

## Technology

- Frontend: React JavaScript/JSX, Vite, Tailwind CSS v4, React Router, Axios,
  Zustand, TanStack React Query, React Hook Form, Zod, Lucide, Sonner.
  Recharts displays observed imported quantities, saved historical backtests
  and separate persisted seven-day store estimates.
- Primary backend: FastAPI, Uvicorn, Pydantic Settings, SQLAlchemy 2.x, PyMySQL
  with its RSA extra, Alembic, PyJWT, pwdlib/Argon2, email-validator.
- Integration service: Node.js, Express, dotenv, zod; Axios is available for
  future adapters.
- Infrastructure: MySQL 8.4 LTS and Redis 7.4 through Docker Compose.
- Experiment processing: Celery, Pandas, NumPy, Scikit-learn and XGBoost use
  the existing Python environment. Native XGBoost JSON and controlled JSON
  manifests avoid loading pickle/Joblib objects. Imports remain synchronous.
  OpenPyXL reads validated XLSX workbooks with explicit identifier handling.

## Repository layout

```text
SmartStock-AI/
  python/             Existing .venv and requirements; app, Alembic, pytest
    app/
      api/routes/     Health, auth, catalog, inventory, imports, ML, POS and data quality
      core/           Settings, logging, lazy MySQL and Redis connections
      models/         Forty-five operational, ML, POS and reviewed-lineage tables
      services/       Authentication, catalog, inventory, cash POS, imports and bootstrap
      workers/        Dedicated Redis/Celery ML queue; no scheduled jobs
      ml/             Read-only adapters, evaluation, guarded release/inference, artifacts
    scripts/          Admin setup; live workflow checks; read-only ZIP inspection
  nodejs/             Existing dependencies; src, built-in Node tests
    src/
      config/         Environment validation and logging
      routes/         Integration-service health route
      middleware/     Safe HTTP errors
  frontend/           Existing Vite React JavaScript project
    src/              API client, components, hooks, layouts, pages, routes, store
  data/
    raw/              Private original datasets (ignored)
    processed/        Generated datasets (ignored)
    sample/imports/   Demonstration product, supplier and historical-sales CSV templates
    uploads/          Private incoming files (ignored)
  docs/architecture/  Service ownership and data flow
  docs/api/           Health, authentication, business and ML experiment contracts
  docs/datasets/      Favorita schema, actual benchmark selection and limitations
  scripts/            Safe environment setup, port checks, HTTP verification
  docker-compose.yml  MySQL and Redis only, persistent named volumes
  .env.example        Compose configuration template
```

Existing environments, installed dependency folders, lockfiles, and assets are
preserved. The existing Kaggle archive in the parent workspace stays where it
was. Phase 6 streams `train.csv` in bounded chunks directly from that archive,
retains four selected store/family series in ignored benchmark staging, and
never imports benchmark rows into operational tables or invents product SKUs.

## Architecture

React calls FastAPI at `/api` and Express at `/integrations` using Vite's local
development proxy. FastAPI alone owns MySQL business data and stock updates;
it owns experiment orchestration. Express will adapt external
systems to that authoritative API. Redis brokers the dedicated Celery ML queue;
MySQL is the authority for job state and results. See [architecture](docs/architecture/README.md) and
[HTTP contracts](docs/api/README.md).

## Windows and Git Bash prerequisites

- Windows with VS Code and Git for Windows (Git Bash terminal).
- The existing Python virtual environment (`python/.venv`, verified with Python
  3.13) and Node.js installation (verified with Node 24 and npm 11).
- Docker Desktop with Linux containers, its WSL 2 prerequisites, and Compose v2.
  Start Docker Desktop and wait for its engine to be ready.
- Default local ports: React 5173, FastAPI 8000, Express 3001, MySQL 23306,
  Redis 6379. On this Windows host, approved private `.env` settings use
  **React 55173 and FastAPI 18000** because Windows reserves the default ports.
  The frontend proxy and both backends' local CORS origins match these ports.

No project or virtual environment needs to be recreated. Use the following exact
Git Bash commands from your existing checkout. Change the first path if you
move the project.

### Configure local environments once

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/setup_env.py
```

The helper creates root, Python, Node and frontend `.env` files when absent. It
generates separate local MySQL user and root passwords and a matching Python
`DATABASE_URL`. For existing Python configuration it appends only missing JWT
settings, including a securely generated signing key; existing credentials and
keys are never replaced. Subsequent runs leave configured files unchanged.
Mismatched existing Python/root credentials or an invalid existing key stop setup.
Never paste `.env` content into logs or commits. Templates contain placeholders.

Configuration responsibilities:

- Root `.env`: Compose MySQL credentials, database/user names, published MySQL
  and Redis ports. Default names are both `smartstock`.
- `python/.env`: `APP_ENV`, backend host/port, `DATABASE_URL`, `REDIS_URL`, exact
  frontend origins, logging level, `JWT_SECRET_KEY`, and
  `JWT_ACCESS_TOKEN_MINUTES` (30 by default, supported range 1-120). Optional
  issuer/audience defaults are `smartstock-fastapi` / `smartstock-web`. The
  signing key needs at least 32 random bytes and is never a frontend variable.
  `IMPORT_MAX_BYTES` defaults to 52,428,800 (50 MiB, maximum 50 MiB);
  `IMPORT_MAX_ROWS` defaults to 5,000 (supported range 1-10,000).
  Optional operator-only `ML_*` settings in `python/.env.example` control
  benchmark/staging/artifact paths, history thresholds and worker deadlines.
  Relative ML paths resolve from `python/`; browsers cannot choose a path.
  Release defaults are `ML_RELEASE_MAX_SOURCE_AGE_DAYS=1`,
  `ML_RELEASE_MAX_WAPE=50` (percent) and
  `ML_RELEASE_MAX_ABS_BIAS_RATIO=0.25`. These are predeclared review gates,
  not thresholds to tune against the final holdout. Operational commands
  additionally require the attested cutoff to be store-local yesterday.
  Settings resolve this file relative to Python, independently of your directory.
- `nodejs/.env`: Node environment, deployment mode, host/port and CORS origins.
- `frontend/.env`: public UI configuration and Vite development proxy targets.
  Every `VITE_` value is public browser configuration; never put secrets there.

Process environment variables override local dotenv files. Keep shell overrides
consistent with your files. If changing ports, update the matching consumer URL,
proxy target, and CORS origin. Restart the affected application after editing
configuration. MySQL credentials in Compose initialize a **new** volume only;
changing a password in `.env` does not change an existing database account.
Keep the existing credentials or change the account deliberately through MySQL.

### Start infrastructure (terminal 1)

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/check_ports.py --infrastructure
docker version
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps
```

Proceed with `up` only if the port check succeeds. For custom infrastructure
ports use `scripts/check_ports.py --ports 23306 6379` with your actual values.
If this project's containers are already healthy, reuse them: their published
ports are expected to be occupied. Do not stop them to rerun the bind check.
Wait for both services to report healthy. MySQL's check executes authenticated
`SELECT 1`; Redis's check executes `PING`. The named MySQL and Redis volumes
persist across container recreation. Both published ports bind to 127.0.0.1.

`docker compose config` is also supported, but its expanded output contains
resolved secrets. Prefer `--quiet` for validation and do not share the expanded
output. Do not stop a service owned by another project to free a port.

### Apply the schema and initialize your administrator

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
python scripts/create_initial_admin.py
```

The reviewed initial revision is `20261030_01`. Its upgrade creates the eight
Phase 2 tables and refuses to overwrite an unexpected existing business schema.
Phase 4 revision `20261031_01` adds `stock_receipts`, `stock_receipt_items`, and
`stock_adjustments` without changing those original tables. Phase 5 revision
`20261101_01` adds five import/history tables without altering those eleven
tables or either older migration. Phase 6 revision `20261102_01` adds three
experiment metadata tables without changing the original sixteen. Phase 7
revision `20261102_02` adds five release/activation/forecast/assessment tables
without altering those nineteen tables or their applied migrations. Phase 8
revision `20261107_01` adds six cash POS/return tables and two nullable stock-ledger
allocation hooks with ownership/check constraints; old movement values stay
unchanged. All earlier applied migrations are preserved. Existing checkouts must run
`python -m alembic upgrade head` before using new endpoints.
Once applied, upgrading to head again does nothing. Never reset/drop a database
or delete volumes to resolve a migration conflict. No schema changes run during
application startup, and tests do not substitute `create_all()` for migrations.

Phase 9 revision `20261108_01` adds eight source-quality tables and the supporting
historical-sale ownership key. Phase 10 revision `20261110_01` adds seven reviewed
dataset/lineage/audit tables and extends only two existing ML origin checks.
No existing columns or business rows are rewritten. See the reviewed migration
and preservation evidence in [Phase 10](docs/phase-10.md).

The initializer asks for your store code/name, admin full name/email, and a
hidden password confirmation. Choose your own password: 12-128 characters with
uppercase, lowercase, number and symbol; no control characters. No default
account is created. Inputs are validated before a single database transaction.
Re-running with the same details is idempotent. Existing passwords/names remain
unchanged; an existing user requires password proof, and disabled records or
cashier memberships cannot be reactivated/promoted by this utility. It is a
trusted local-operator tool, not a public registration API.

If Git Bash cannot provide hidden input, use
`winpty python scripts/create_initial_admin.py`. The utility refuses echoed
password fallback. Do not put passwords in command arguments or source files.

### Start FastAPI (terminal 2)

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

The launcher reads `BACKEND_HOST` and `BACKEND_PORT` from `python/.env`.
On 2026-11-07, the owner authorized persisting `127.0.0.1:18000` in that file
because this host's Windows reservation 7982-8081 includes port 8000.
The portable source/template defaults remain 127.0.0.1:8000. Start one API
instance in your terminal; a prior background instance must release the port first.
For reload while developing, use:

```bash
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 18000
```

Uvicorn CLI flags control the listening address in that form. Launching from
the repository root also works without changing dotenv discovery:

```bash
./python/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir python --host 127.0.0.1 --port 18000
```

FastAPI starts without opening MySQL/Redis connections. `/api/health` reports
process liveness; dependency checks report HTTP 503 while services are absent.
Swagger is at <http://localhost:18000/docs> on this host.

### Start the ML worker (terminal 3)

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

Start this worker before confirming a training or deployment-refit request. The Windows `solo` pool
is a local development workaround; Celery does not provide supported production
Windows operation. There is no Celery Beat or scheduler. Keep one development
worker, one queue and one XGBoost CPU thread. The backend also fences duplicate
task delivery and global admission in MySQL. Wait for a running experiment or
refit to finish before stopping its worker. A lost worker becomes recoverable through the
explicit expired-lease action, never an automatic retraining loop.

### Start Express (terminal 4)

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev
```

This reuses the existing Nodemon installation. `npm start` runs the same service
without the watcher. Default address: 127.0.0.1:3001. Ctrl+C initiates a bounded,
graceful shutdown. No MySQL credentials belong in this service.

The approved `nodejs/.env` CORS list includes both localhost and 127.0.0.1
on ports 55173 and 5173. Python's allowed frontend origins include 55173 too.
Keep these exact local origins aligned with the frontend port; a browser request
can otherwise be rejected even when a health request without Origin succeeds.

### Start React (terminal 5)

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev
```

Open <http://localhost:55173/login> on this Windows host and sign in using the
account you initialized. The configurable Vite default remains 5173 for hosts
where that port is available.
The authenticated dashboard is `/app`; Admin catalog pages are `/app/products`,
`/app/categories`, and `/app/suppliers`. Profile is `/app/profile`; Admin user
management is `/app/users`; ADMIN Data Imports starts at `/app/imports`.
The ADMIN experiment workspace is `/app/ml`; training, saved runs and inactive
model versions are at `/app/ml/train`, `/app/ml/runs` and `/app/ml/models`.
ADMIN forecasts are at `/app/forecasts` and `/app/forecasts/:forecastId`;
read-only coverage review is at `/app/reorder`. The models page also lists
separate reviewed deployment releases and explicit activation/deactivation.
Cash POS is `/app/pos`, own-role sale history is `/app/pos/sales`, and receipt
details/print/ADMIN return review are `/app/pos/sales/:saleId`. ADMIN observed
cash POS summaries are `/app/pos/summary`.
Both roles can access `/app/status`. Public Phase 1
connectivity remains at `/connectivity` and the original overview at `/foundation`.
Every service status is based on real HTTP checks. No inventory, sales or forecast
statistics are fabricated. Vite uses its configured port strictly; an occupied port causes a
clear failure instead of silently changing ports. Reuse an already running server.

On this host, Windows reserves TCP range 5141-5240, so Vite cannot bind default
port 5173 (`EACCES`). The approved `frontend/.env` now sets loopback host,
`FRONTEND_PORT=55173` and `FASTAPI_PROXY_TARGET=http://127.0.0.1:18000`, so plain
`npm run dev` uses the matching port and API target. No Windows network settings
were changed. The earlier [Phase 5 verification](docs/phase-5.md) used temporary
overrides before these local settings were persisted.

Access tokens live only in browser application memory. Reloading requires login
again. Logout clears the local session and private query cache; it does not
revoke a JWT on the server. Protected pages verify `/api/auth/me`, and the backend
rechecks user/store/membership status and current role on every request.

The development proxy defaults `/api` to 127.0.0.1:8000; this host's private
`FASTAPI_PROXY_TARGET` setting forwards it to 127.0.0.1:18000. It rewrites
`/integrations/health` to Express `/health` at 127.0.0.1:3001.

## Catalog management

An ADMIN can create, inspect, edit, deactivate and reactivate categories,
products and suppliers in the current store. Each page supports server-side
search, status filters, sorting and pagination; products also have a category
filter. Deactivation requires confirmation and preserves the row and historical
references. The dashboard reads actual active catalog counts from MySQL.

The APIs are `GET`/`POST /api/categories`, `/api/products`, and `/api/suppliers`,
with `GET`/`PATCH`/`DELETE` on each `/{id}` detail URL.
`GET /api/dashboard/summary` provides current-store active counts. All writes,
supplier reads, and summary access require ADMIN. CASHIER may read active
products/categories through the API; management pages and their navigation are
ADMIN only. Existing user management, profile and system status remain available
according to role. Both queries and counts derive store scope from verified
membership, never a client-provided store ID.

Names and appropriate text fields are trimmed. Category names, product SKUs,
and non-null barcodes are unique per store, including inactive records. SKU is
uppercased; barcode stays a string and retains leading zeros. Suppliers reject
the same normalized `(name, email, phone)` tuple per store, while allowing a
shared name with different contacts. Email and Pakistan/international phone
formats are validated. See [API contracts](docs/api/README.md) for exact limits.

Send prices as decimal strings, such as `"280.00"`; integers are also accepted
for whole values, but JSON floating-point values are rejected. Money is stored
as Decimal with two fractional digits and displayed in PKR. Minimum stock is a
three-decimal low-stock and future reorder threshold. Products must reference a category in
the current store; creation/reactivation of an active product requires an active
category. There is no editable current-stock field. Products without batches
have zero stock and a **Not initialized** state; quantities change only through
the audited inventory workflows below.

## Inventory operations

Open `/app/inventory` for real stock and totals. ADMIN workflows are
`/app/inventory/receive`, `/app/inventory/batches`, `/app/inventory/movements`,
`/app/inventory/adjustments` and `/app/inventory/alerts`. Products link directly
to their stock, batches, receiving and movements. The dashboard retains catalog
counts and adds actual inventory metrics. CASHIER may read active-product stock
and product-specific batches; mutations, supplier documents, audit, alerts,
reconciliation and store-wide summary require ADMIN.

Receive 1-100 lines from an active current-store supplier for active products.
Enter quantities, purchase costs and optional batch numbers/expiry dates, preview
and confirm. Repeated products need distinct batch/expiry combinations. Each line
creates a separate batch, receipt item and RECEIPT movement; no silent merging.
Missing batch numbers become `REC-<receipt-id>-<line-number>`. Batch IDs identify
physical lots. Historical line costs do not change product catalog prices.
Totals round each exact quantity-times-cost line half-up to two decimals, then
sum. All lines and ledger entries commit together or roll back.

Receiving/adjustments persist store-scoped idempotency keys. Identical retries
return the original document; changed payloads conflict with HTTP 409. Keep the
same intended payload/key for an uncertain request. The UI retains retry intent;
MySQL uniqueness and locking also prevent concurrent duplication.

- **On hand:** sum of remaining physical batch quantities.
- **Expired:** remaining quantity with expiry before the store's local date.
- **Sellable:** on hand minus expired; expiry today and no expiry remain eligible.
- **Low stock:** sellable quantity <= minimum stock, including zero.
- **Out of stock:** sellable quantity equals zero.
- **Not initialized:** no batches exist; return zero without fabricated opening stock.

The store timezone defaults to Asia/Karachi. Physical totals include inactive
products' remaining stock; low/out counts cover active products. Expiring counts
cover positive balances expiring today through 30 days; recent receipts cover
the rolling last seven days. Alerts include cumulative 3/7/30-day windows,
expired and no-expiry batches. Calendar expiry never silently deducts stock.

Adjustment types: `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`, `DAMAGE`, `EXPIRY_DISPOSAL`.
Each requires a reason and confirmation. Deductions lock selected batches or
allocate physical FEFO (dated first, null expiry last, ID tie-breaker), reject
insufficient stock, and never create negative balances. Disposal uses expired
batches only. Positive adjustments create traceable `ADJ-<adjustment-id>` batches
without invented supplier purchases or rewriting original received quantities.
Every affected batch gets a signed movement with actor, timestamp and reference.
Movement/documents have no edit/delete API. Correct mistakes using an explicit
compensating adjustment referencing and exactly reversing the original movement;
restoration preserves expiry. Reconciliation reports batch/ledger differences
without repair. Phase 8 reuses the sellable FEFO planner for atomic cash sales
and adds separately audited positive return movements.

See [Phase 4](docs/phase-4.md) and [API contracts](docs/api/README.md) for endpoints,
filters, validation, migration review, verification and limitations.

## Cash POS and audited returns

Open `/app/pos` as CASHIER or ADMIN. Enter a barcode/SKU and press Enter, or
search manually, then adjust the cart quantities. Identifiers remain strings;
repeated scans merge quantities without losing leading zeros. Exact-match
ambiguity requires explicit selection. Review the real quote, enter cash
tendered, then confirm checkout. The backend rechecks current prices, active
products and unexpired physical stock under the shared store/product/batch
locks. A changed reviewed price/total requires another confirmation. Missing
initialization, expired-only or insufficient sellable stock rejects checkout.

One MySQL transaction saves immutable sale/price/cash snapshots, FEFO batch
allocations, negative SALE movements and remaining balances. No partial sale
or negative stock is allowed. Quantities retain three decimals; line amounts
round half-up to cents and totals remain exact Decimal. This phase is cash-only
PKR with an explicit zero-tax development policy; discounts, card authorization,
payment providers and tax filing are outside scope.

Keep the same operation key and exact reviewed payload after a timeout or
uncertain response. The interface preserves this intent in memory and offers
explicit retry/key recovery. The server returns the original committed receipt
without another deduction. Logout/store/session changes clear sensitive memory.
Sales history is `/app/pos/sales`; cashiers see only their own receipts, while
ADMIN sees all current-store receipts. Each receipt has browser print styling.

ADMIN returns are reviewed from the originating receipt. Partial/full cash
refunds append quantity, reason, actor, original allocation lineage and an
explicit physical condition/restock decision. Cumulative quantity/value caps
prevent duplicate refund/restock, including concurrent requests. Only explicitly
sellable goods can restore eligible original unexpired batches with positive
RETURN movements. Damaged/expired nonrestock returns record financial evidence
and do not increase stock. Completed sales and old movements are never deleted
or silently voided. Reconciliation and existing stock alerts use the real
committed SALE/RETURN ledger values immediately.

ADMIN `/app/pos/summary` shows actual POS_LIVE gross sale value, cash refunds,
net value and product/date quantities. Refunds use their event date. Imported
history remains untouched and separate; POS is not copied into it or silently
added to Phase 6/7 training. Missing dates are not fabricated zero demand.
Register-day close evidence and source reconciliation require a separate review.
Saved forecasts/assessments remain immutable; live stock views refresh after
sales/returns. See [Phase 8](docs/phase-8.md) for contracts, audit/locking policy,
concurrency verification and exact Windows commands.

## Sales data quality (ADMIN)

Open `/app/data-quality` to review current-store source provenance, possible
import/POS overlaps, daily coverage evidence and a read-only training-readiness
preview. Register real exporter/register scopes explicitly; test/demo sources
remain TEST. Similar transactions are candidates for human review, never
automatic duplicates. A late import, POS event or policy change makes prior
coverage stale and requires another audited review.

Complete source coverage requires actual prior-day close/export evidence.
True per-product zeros additionally require explicit historical product-offering
attestation; missing dates, excluded records and closed days are not invented
zero demand. Returns stay separate on their return event date. Preview lineage,
exclusions, unknown inventory context and refusal reasons remain visible.
Phase 9's `training_connected` remains false. Phase 10 uses a separate approved
dataset and origin; it never flips an old preview's meaning. Legacy extraction
and operational releases remain separate. See [Phase 9](docs/phase-9.md) for
contracts, exact evidence rules, concurrency tests and verification results.

## Reviewed observed-sales datasets (ADMIN)

Open `/app/data-quality/reviewed-datasets` to declare a finite date range,
registered source policy and products with external historical SKU/unit evidence.
Review exact 31-day blocks, retained/excluded native facts, genuine day closes,
verified zeros, unknowns and leakage-safe evaluation windows. Only enabled
VERIFIED_REAL non-test sources and complete prior open days qualify. TEST/DEMO,
unverified history, unresolved duplicates or missing dates remain blocked.

Approval needs its own version/hash, reason, evidence and acknowledgements.
Requesting evaluation is another confirmed action through the existing training
endpoint and Redis/Celery queue. The new `reviewed_sales` origin pins dataset ID,
hash and approved audit version at admission and every worker publication gate.
Same-key retries preserve the original intent; GET shows current task state.
Late source/review/identity changes require a new assessment and approval.

The existing 20 features, three chronological seven-day origins, validation-only
selection, baseline comparisons and CPU XGBoost are reused. Decimal lineage is
preserved before explicit float64 feature conversion. Reviewed model metrics are
observed-sales experiments; no automatic release/activation is possible.
`REVIEWED_RELEASE_UNSUPPORTED` explicitly fences this origin from Phase 7.
See [Phase 10](docs/phase-10.md) for limits, API examples, verification and commands.

## Data imports and historical sales

ADMIN opens `/app/imports` and selects products, suppliers or historical sales.
Upload a CSV/XLSX, review mapping and row validation, then explicitly confirm the
reviewed revision. Uploading persists staging only. Preview and import history
survive application restarts. History and detail pages are `/app/imports/history`
and `/app/imports/:importId`; individual upload pages end in `/products`,
`/suppliers` and `/sales`. CASHIER cannot access import APIs or management pages.
Every read and write derives store scope from the verified current membership.

Download proper-header CSV templates from the page or
`GET /api/imports/templates/products`, `/suppliers` and `/sales`. Files under
`data/sample/imports/` contain clearly identified demonstration data. Importing
a template still requires explicit confirmation; its rows are not real sales.

Supported canonical fields:

- Products require `sku,name,category,selling_price`; optional fields are
  `barcode,purchase_price,minimum_stock,unit,supplier,description`.
- Suppliers require `name`; optional fields are `phone,email,address`.
- Sales require `date,invoice_number,line_number,quantity,unit_price` and at
  least one of `sku,barcode`; optional fields are `discount,on_promotion`.

CSV is comma-delimited UTF-8 with or without BOM, a header and at least one
nonempty data row. Standard quoting is supported. XLSX must be a real workbook
with exactly one visible worksheet; formulas, macros, external links, unsafe
archive/XML structures and nonfinite numbers are rejected. SKU, barcode, invoice
and phone cells must be text to preserve leading zeros. Default bounds are
50 MiB, 5,000 nonempty rows, 100 columns and 4,000 characters per cell; expanded
XLSX is limited to 100 MiB. Raw uploads are not retained or publicly served.
Original/normalized rows, mappings and errors are durably staged in MySQL.

Exact canonical headers map automatically. For alternate headers, choose each
expected field's source column, validate and review again. Named column/date
mapping templates are store-specific. Product/supplier policies explicitly skip,
update or reject existing records. Updates preserve blank/unmapped optional
values. Missing categories need explicit approval before they can be created
at confirmation. An optional product supplier name validates an existing active
current-store supplier and records provenance; the current Product model has no
supplier association. Imports never create supplier purchases or receipts.

Catalog imports are atomic by default. A deliberate partial-import choice may
commit valid catalog rows together while retaining errors and a visible partial
result. Historical sales require every blocking error resolved or its source
row explicitly rejected. Unknown products may be mapped to an existing
current-store product; conflicting known SKU/barcode identities remain blocked.
Neither CSV ownership fields nor stock balances can be imported. Initialize
physical inventory through audited receiving/adjustments.

Sales dates use explicit `YYYY-MM-DD` (ISO) or selected `DD/MM/YYYY` (DMY),
retaining the source's store-local day. Quantity must be positive with at most
three decimals; money is nonnegative Decimal with at most two. `discount` is
the whole line's monetary discount, no greater than quantity times unit price.
Promotion accepts `true/false/1/0`. Invoice numbers preserve string identity and
zeros; line numbers are canonical positive integers.

File checksums warn about repeated uploads. The case-sensitive historical key
`(store_id,source_system,invoice_number,line_number)` also protects overlapping
files: identical lines skip, conflicting values block, and confirmed retries
return the original result. Keep one stable source-system name for the same
real export. Preview revisions plus locking detect intervening changes before
one transaction commits catalog/history rows and completed status. Durable
states are `UPLOADED`, `READY`, `COMPLETED`, `FAILED` and `CANCELLED`;
`VALIDATING`/`IMPORTING` are reserved synchronous states, not worker progress.

The dashboard retains existing metrics and adds real import counters and
observed daily sales quantities. Read-only `/api/historical-sales/summary`
supports store-scoped product/date filters, exact decimal totals and up to 366
inclusive days. Defaults cover 90 days ending on the latest matching sale.
Missing dates are not filled with zeros. Imported analytical history creates
no batches, receipts, stock movements or physical-stock deductions. This
observed-sales chart remains historical; operational estimates have a separate
reviewed forecast workspace.

See [Phase 5](docs/phase-5.md), the [complete import contracts](docs/api/README.md)
and [Favorita dataset boundary](docs/datasets/favorita.md) for rules, verification,
limits and future dataset preparation.

## Reviewed seven-day store forecasting

Open `/app/forecasts` to inspect actual store readiness. A product needs
contiguous genuinely observed daily history, an explicit complete-day cutoff,
and a completed store-specific seven-day evaluation. Every active product must
be represented; unknown dates, missing products and stale exports block serving.
Imported sale lines require positive quantities, so absent zero-sale dates
cannot currently be represented as confirmed zero observations. Do not fill
them automatically. The original empty store remains ineligible and links to
`/app/imports/sales`.

Review validation-selected accuracy, baseline comparisons, per-product errors
and signed bias in `/app/ml/models`. Confirm a separate release refit, wait for
its real worker state to become READY, then explicitly review activation. Only
one release is active per store/seven-day horizon. Prior releases are retained
for an explicitly reviewed rollback while their lineage remains eligible.
Neither training nor release completion activates a model automatically.

Forecasts start on the date after the attested fully observed cutoff. Current
operational commands require yesterday's store-local cutoff and a timestamp
no more than fifteen minutes old, with no future timestamp. The first forecast
date can therefore be today. Saved dates are never relabelled as tomorrow.
Only seven days are supported; 14/30 days remain disabled until separately
backtested. Predictions describe observed sales, not unconstrained demand,
revenue, profit or a calibrated confidence interval.

Coverage assessment reads actual inventory and simulates expiry-aware FEFO
allocation over explicitly supplied lead time plus review period, capped at
seven days. Safety quantity, unit increment and conservative full-day planning
acknowledgement are required. Unknown stock or assumptions, stale forecasts,
and missing coverage produce refusal states and null quantities. Results are
provisional manual review; no supplier association, inbound order or purchase
is invented. Later receipts/adjustments require a new stock snapshot assessment
and do not rewrite past forecasts. See [Phase 7](docs/phase-7.md) for the exact
formula, limitations, API contracts and verification evidence.

## Health checks

- Frontend on this host: <http://localhost:55173>
- FastAPI liveness on this host: <http://localhost:18000/api/health>
- MySQL through FastAPI: <http://localhost:18000/api/health/database>
- Redis through FastAPI: <http://localhost:18000/api/health/redis>
- Swagger on this host: <http://localhost:18000/docs>
- Express: <http://localhost:3001/health>
- Express through Vite on this host: <http://localhost:55173/integrations/health>

From the repository root:

```bash
BACKEND_PORT=18000 FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py
curl --fail http://127.0.0.1:55173/api/health
curl --fail http://127.0.0.1:55173/api/health/database
curl --fail http://127.0.0.1:55173/api/health/redis
curl --fail http://127.0.0.1:55173/integrations/health
```

These checks fail if any dependency is unavailable or a service returns an
unexpected identity/status. They make actual HTTP requests, including real
database and Redis checks through FastAPI.

## Tests and build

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

Python's basic health tests require no infrastructure. Integration tests attempt
actual MySQL/Redis connections and skip with an explicit reason if the service
is unreachable; an available service must pass its real check. Node uses the
built-in test runner. Frontend tests cover HTTP and loading/error rendering.
The frontend build writes ignored `frontend/dist/`.

Phase 9 verification passed **1,098 backend tests**, **437 frontend tests**,
**8 Node tests**, the frontend production build and changed-file lint.
Repository-wide `npm run lint` was also run and still reports the same fifteen
pre-existing errors in seven untouched foundation/auth/inventory files.
See [the Phase 9 report](docs/phase-9.md) for the complete file inventory,
exact commands, actual HTTP/restart evidence, unchanged original data/artifact
hashes and the browser-availability limitation. Migration `20261108_01` is
applied with no Alembic drift. The quality preview remains disconnected from
training. Temporary verification app servers were stopped at handoff; ports
18000/3001/55173 are free for user terminals, with MySQL/Redis left healthy.

Phase 10 recovery verification on **16 November 2026** passed the complete
backend **1,264 tests**, serial frontend **499 tests**, Node **8 tests**, build,
Ruff and changed-file ESLint. The complete real live verifier passed concurrent
201/200 assessment, real Celery TEST-provenance refusal, owned API restart
persistence and late-source rejection. Original 38-table and recovery 45-table
preservation, protected files and original Docker volumes also passed. The
11 November failures remain recorded as historical evidence. Global ESLint
retains the same **15 pre-existing errors**. See [the current Phase 10 report](docs/phase-10.md)
for signoff, actual command dates, logs, complete inventory and safe Git Bash
commands. Reviewed models remain inactive; reviewed-origin release/activation
is unsupported. Phase 11 has not been implemented.

Alembic manages forty-five tables through reviewed revisions; no migration, table creation, or
`create_all()` runs at startup. Generate and review future migrations before
applying them. Schema tests verify composite foreign keys and constraints on
real MySQL. Authentication/initializer/catalog tests use generated records and outer
transactions with savepoints; they roll back their writes and never reset a
database. The Phase 6 worker performs real bounded experiments; no schedules run.

For a live HTTP authentication smoke test with all local services running:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/verify_auth_flow.py
python scripts/verify_catalog_flow.py
python scripts/verify_inventory_flow.py
python scripts/verify_import_flow.py
```

This development-only utility uses random temporary credentials, makes real
requests through Vite, checks committed MySQL persistence and roles, and removes
only records created by that invocation. It prints no passwords or tokens.

The import verifier uploads through Vite, previews before committing, checks
three products/two suppliers and analytical sales in MySQL, repeat/overlap
deduplication, sparse product updates, XLSX, permissions and unchanged inventory.
For restart verification, run the verifier with `--pause-for-restart`, wait for
`RESTART_READY`, restart only this project's
FastAPI terminal, then press Enter in the verifier. It retains generated
credentials only in memory and checks persisted history plus idempotent replay.
See [Phase 5 verification](docs/phase-5.md) for the full procedure and results.

For Phase 6, keep the worker running, open `/app/ml`, review the separate dataset
quality/eligibility panels, and explicitly confirm one seven-day experiment.
Empty current-store history must remain an insufficient-data state. Favorita
is a public store/family development benchmark, never a claim about this store's
SKU accuracy. Saved runs expose validation/test metrics and historical backtests;
evaluation versions remain inactive. Store deployment is a separate Phase 7
review/refit/activation workflow. The [Phase 6 report](docs/phase-6.md) gives the actual
selection, leakage controls, metrics, worker verification and test commands.

The catalog verifier logs in through Vite, creates temporary Dairy categories,
Milk 1 Liter products and suppliers in two isolated stores, checks Decimal
persistence, edits/search/pagination, dashboard counts, Cashier restrictions,
cross-store denials and soft deactivation, then removes only its own records.
For browser verification, log in with your existing Admin account, open the
three catalog pages, add Dairy and Milk 1 Liter, edit the selling price, search
for it, and check the dashboard. Log in as a Cashier to confirm management links
and direct management routes are denied. Browser-created records are real
business data; deactivate them if you no longer need them. Automated tests use
isolated fixtures instead. See [Phase 3 results](docs/phase-3.md).

If restoring dependencies in the future, reuse the existing environments:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m pip install -r requirements.txt
cd ../nodejs
npm ci
cd ../frontend
npm ci
```

These are recovery commands, not a requirement to recreate installed projects.
`pymysql[rsa]` includes support needed for MySQL 8.4's default authentication.

## Stop safely

Wait for any running ML experiment or deployment refit to complete. Press Ctrl+C in its Celery
terminal for a warm shutdown, then in React, Express and FastAPI. Then:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

This removes this Compose project's containers/network and retains named data
volumes. Never add the volume-removal flag. Do not remove unrelated containers
or volumes. `deactivate` leaves the Python virtual environment in each shell.

## Troubleshooting

- **`docker: command not found`:** install Docker Desktop with Compose, reopen
  Git Bash/VS Code so PATH is refreshed, start Docker Desktop, then retry
  `docker version`. Configuration can exist before Docker is available; that
  does not verify database connectivity.
- **Docker daemon unavailable:** wait for the Linux container engine to become
  ready; check Docker Desktop's WSL 2 status.
- **Port occupied/reserved:** run `scripts/check_ports.py` before starting the
  stack. Windows reserved port ranges can block binding even when no process
  is listening. The default MySQL host port **23306** must pass the bind check.
  Identify any existing process in Windows and leave unrelated services running.
- **Database HTTP 503:** check `docker compose ps`, startup health and matching
  root/Python credentials. Host applications use `127.0.0.1:23306`;
  container-to-container connections use `mysql:3306` on the Compose network.
- **MySQL access denied after editing `.env`:** existing volume credentials
  remain authoritative; restore their matching configuration or explicitly
  update the database account. Preserve the volume.
- **Redis HTTP 503:** check Redis health and `REDIS_URL` port 6379. Redis is
  local development infrastructure; its port is bound only to loopback.
- **`cryptography` / authentication plugin error:** activate the existing venv
  and run `python -m pip install 'pymysql[rsa]'`; keep MySQL's default auth.
- **Module not found:** activate `.venv/Scripts/activate`, use `python -m ...`
  from `python/`, or use the documented root command with `--app-dir python`.
- **Vite 502/connection error:** start the corresponding backend. A 503 from
  `/api/health/database` or `/redis` means FastAPI responded but that dependency
  is unavailable. Check frontend proxy targets, not browser database access.
- **CORS error:** use the listed local URLs. For another origin, explicitly add
  it to both backends' allowed origins; never replace the list with `*`.
- **Login HTTP 503:** check MySQL, migrations, and a private `JWT_SECRET_KEY`
  of at least 32 random bytes. Run the root environment helper to add missing
  auth settings; it will not overwrite an invalid existing key. Restart FastAPI
  after editing its environment. Do not put the signing key in React configuration.
- **Login HTTP 401:** email/password/store code, active user, active store and
  active membership must all be valid. The response intentionally does not reveal
  which account detail failed. Use the initializer to create your own account.
- **Admin HTTP 403:** current store membership must be ADMIN. Changing IDs or
  supplying a role/store in the cashier form cannot grant privileges.
- **Catalog HTTP 409:** the current-store category name, SKU, barcode or supplier
  contact tuple already exists, including inactive records. Edit/reactivate the
  existing record or choose a distinct value; do not delete history to free a key.
- **Catalog HTTP 422:** check highlighted fields, decimal precision, and category
  state. Send money as decimal strings. An active product needs an active
  current-store category when newly created, moved or reactivated.
- **Import HTTP 413:** reduce file/body size within the server's configured
  bounds. Do not raise limits to load the separate Favorita benchmark.
- **Import HTTP 422:** inspect persisted row errors, map required headers,
  approve missing categories explicitly and resolve/reject unknown products.
  Spreadsheet identifiers must be text; dates require the selected format.
- **Import HTTP 409:** reload and review the saved revision or transaction-key
  conflict. Retry a timed-out confirmation with the same import/revision; review
  completed history before making a new upload. Conflicting sales are never
  overwritten. Keep a stable source-system identifier for the same real source.
- **PowerShell blocks `npm.ps1`:** use Git Bash as documented, or `npm.cmd` in
  PowerShell. No global execution-policy changes are needed.
- **Production preview has no backend proxy:** `npm run build` verifies the
  frontend bundle; Vite's development proxy is not a production gateway.
  A future deployment needs an actual reverse proxy or explicit public API URLs.
- **ML remains QUEUED:** verify Redis and the worker's exact `smartstock_ml`
  queue. Do not submit another key for the same uncertain request. Run history
  persists independently of Celery's result backend.
- **ML reports insufficient data:** import genuine source sales through the
  existing reviewed workflow. Each included series needs usable common
  calendar origins; 30/90 observed-day thresholds are eligibility heuristics,
  not accuracy guarantees. Do not fabricate days or lower the safety bounds.
- **ML HTTP 409:** review the immutable request key, dataset fingerprint or
  globally active run. Recover an expired lease explicitly only after its
  worker is no longer alive; an active execution lock prevents recovery.
- **ML HTTP 503:** check Redis/MySQL/worker access. Queue acknowledgement can
  be uncertain; inspect the persisted request before starting a new intent.
- **pytest temporary-directory permission error:** use a newly named directory
  under ignored `data/processed` with an absolute `--basetemp` path and an
  absolute `-o cache_dir=...` path. This works around this host's Windows temp/
  cache permission problem without changing system ACLs. The successfully
  verified path pattern and exact Git Bash commands are in the Phase 6 report.

## Later phases

1. Phase 11: separately reviewed Purchase Orders/Procurement. Do not automatically
   place supplier orders or mutate stock from model output.
2. External e-commerce adapters, live updates, offline operation and stronger
   complete-day sales coverage evidence.
3. Deployment hardening and optional document assistance.

Phases 1-10 implement connectivity, schema/authentication, catalog, inventory,
validated imports, isolated experiments, reviewed store forecasting/read-only
coverage assessment, atomic cash POS, audited source-quality preparation and an
explicit approved observed-sales evaluation adapter. Reviewed-origin operational
release remains unsupported. Phase 11 and production deployment are not implemented.
