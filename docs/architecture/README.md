# SmartStock AI architecture

```mermaid
flowchart TD
    React[React Frontend :5173] -->|/api via Vite proxy| FastAPI[FastAPI Primary Backend :8000]
    React -->|/integrations via Vite proxy| Node[Node.js Integration Service :3001]
    FastAPI --> MySQL[MySQL 8.4 host :23306]
    FastAPI --> CashPOS[Cash POS: atomic FEFO sales and audited returns]
    CashPOS --> MySQL
    FastAPI --> Quality[Source quality: provenance, overlap and daily evidence]
    Quality --> MySQL
    FastAPI --> Redis[Redis :6379]
    FastAPI -->|Persist intended experiment| Runs[MySQL ML metadata]
    FastAPI -->|Publish bounded task| Redis
    Redis --> Worker[Celery ML worker, Windows solo development pool]
    Worker -->|Read-only source extraction| MySQL
    Worker --> ML[Baselines and XGBoost historical evaluation]
    ML --> Artifacts[Ignored native JSON artifacts]
    Worker -->|Persist inactive results| Runs
    Node -. Future .-> POS[External POS adapters]
    Node -. Future .-> Commerce[E-commerce integrations]
```

React and both backends run on Windows in VS Code terminals. Only MySQL and
Redis run under Docker Compose. Infrastructure ports publish on 127.0.0.1;
MySQL and Redis each have a named persistent volume and health check.
The diagram shows default application ports; this Windows host currently uses
approved runtime overrides React **55173** and FastAPI **18000**, with the
matching Vite proxy target, because 5173 and 8000 are Windows-reserved.

FastAPI is the authoritative owner of business data, stock mutations,
schemas, migrations, imports, forecasting and job orchestration. Express owns
external protocol adaptation, webhook ingestion and synchronization in later
phases. Those adapters must call the authoritative FastAPI workflows. They
must not independently mutate stock or maintain a conflicting inventory model.

The browser communicates only over HTTP. It has no database/Redis credentials
or direct infrastructure connection. Vite's development proxies preserve a
single browser origin; each backend also permits only explicit local frontend
origins for development. The integration proxy strips `/integrations`.

FastAPI liveness is independent of infrastructure readiness. Its dependency
endpoints lazily open connections and execute real `SELECT 1` and Redis `PING`
operations. Unavailable resources produce sanitized HTTP 503 responses without
connection strings or tracebacks. The UI validates response identities and
statuses; errors and unavailable dependencies remain visible individually.

SQLAlchemy provides a reusable session dependency, connection pooling and
`pool_pre_ping`. Alembic shares the ORM metadata and environment configuration.
The reviewed initial migration `20261030_01` creates the eight foundational
tables below. Schema changes use migrations; application startup does not
call `Base.metadata.create_all()`. Redis configuration remains reusable by
the Celery foundation; no tasks or scheduled workers run in Phase 2.

Local environment files are ignored. The setup helper preserves existing
credentials and settings, and adds a private random JWT signing secret when
missing. Settings paths are resolved relative to the owning project, allowing
root-directory launch.
Node has no MySQL configuration. Frontend environment values are public and
contain no secrets. Development configuration is not a production deployment.

ML code belongs under `python/app/ml`, with read-only data adapters, calendar
features, chronological evaluation, bounded training and ignored artifacts.
Phase 7 provides explicitly reviewed seven-day store prediction and immutable
coverage assessments. POS data is not included in its training adapter.
Private datasets belong under
the ignored data directories. Existing datasets stay in their original location.

## Store-aware schema

All tables use MySQL-compatible SQLAlchemy mappings, InnoDB and `utf8mb4`.
Integer primary keys identify records. Timestamps are stored as naive UTC
values; API user timestamps and token expiration explicitly include UTC.
`stores.timezone` defaults to `Asia/Karachi` for future local presentation and
does not change the UTC storage convention.

- `stores` holds the unique store code, name, optional address/phone, timezone,
  active state and timestamps.
- `users` holds the unique normalized email, name, Argon2 password hash,
  active state, timestamps and optional last-login time.
- `store_memberships` links a user to a store with `ADMIN` or `CASHIER`,
  active state and creation time. A unique `(user_id, store_id)` constraint
  allows at most one membership per user/store pair while permitting future
  memberships in several stores.
- `categories` belongs to a store; category names are unique within that store.
- `suppliers` belongs to a store and holds future contact information.
- `products` belongs to a store and category. SKU and non-null barcode are
  unique within a store. Purchase/selling prices use `DECIMAL(12,2)`;
  minimum stock uses `DECIMAL(14,3)`.
- `inventory_batches` belongs to a store/product, optionally references a
  supplier, and prepares decimal received/remaining quantities, batch number
  and expiry date.
- `stock_movements` prepares a signed decimal quantity change, movement type,
  optional batch/reference and optional creating user within the store.

Phase 2 prepared these models. Phase 3 adds category, supplier and product
management using the same schema. Phase 4 adds receiving, batch balances and
movement history using these existing inventory tables, supplemented by three
new immutable document tables.

Composite foreign keys enforce store ownership for product/category,
batch/product and batch/supplier references. A movement's batch reference
must match both its store and product. An optional movement creator must have
a membership in that store. Supporting unique keys and indexes enable these
constraints and store-scoped queries. Restrictive foreign-key behavior avoids
cascading deletion. Check constraints reject negative prices/minimum stock,
invalid batch quantities and zero quantity-change movements. Future write
services must also validate ownership, permission and business rules before
changing these records.

## Authentication and authorization

```mermaid
sequenceDiagram
    participant Browser as React browser
    participant API as FastAPI
    participant DB as MySQL
    Browser->>API: POST /api/auth/login (email, password, store_code)
    API->>DB: Read user, store and active membership
    API->>API: Verify Argon2 password and account state
    API-->>Browser: Short-lived JWT and safe user/store/role
    Browser->>API: Protected request with Bearer token
    API->>API: Validate signature, issuer, audience and expiration
    API->>DB: Re-read current user/store/membership
    API->>API: Enforce current role and store scope
    API-->>Browser: Authorized response or safe 401/403
```

JWTs identify the user and current store and include issue/expiration times.
The HS256 signing secret comes from private environment configuration; access
tokens default to 30 minutes. Missing or short signing configuration disables
authentication safely with HTTP 503 while leaving health checks available.
Passwords are hashed with Argon2. Unknown users and inactive/invalid account
states share a generic HTTP 401 response. Application logs exclude passwords,
hashes, bearer tokens and database exception text. API errors exclude sensitive
inputs and exceptions; only successful login returns the issued access token.

Every protected request checks current user, store and membership state in
MySQL. Permissions come from the current membership, so disabling access or
changing a role affects already-issued tokens on their next request.
`get_current_user()`, `get_current_store()` and `require_role()` provide
reusable API dependencies; administrative services also enforce authorization.

An `ADMIN` can view their current store, list its users and create new
`CASHIER` accounts for it. A `CASHIER` can view their own profile/current store
and the authenticated application foundation, but cannot call admin APIs.
Administrative operations do not accept arbitrary role or store-ID inputs.
An existing global email is a safe conflict; cashier creation never attaches
an existing user to another store or changes an existing password or role.
Each account/membership creation succeeds or rolls back as one transaction.

The interactive `python/scripts/create_initial_admin.py` utility creates the
first store/admin under explicit operator control with a hidden password
prompt. It is never run during application startup. Repeating it preserves
existing records; existing accounts require password verification, and
existing disabled or cashier memberships are not silently reactivated or
promoted. There are no predictable default credentials or public registration.

React uses Axios, Zustand and React Router. The access token remains only in
application memory; a full reload requires login. Protected routes and role
navigation guide the interface, with FastAPI enforcing the actual permission.
HTTP 401 clears the matching client session and HTTP 403 presents an
access-denied state. Logout clears client memory and does not revoke an
already-issued token on the server. Refresh tokens and persistent sessions
are outside Phase 2.

The existing connectivity view remains available and uses real HTTP health
responses. Authenticated `/app` and `/app/profile` provide the application
foundation; `/app/users` is admin-only. These pages display no fabricated sales
or forecasting statistics. See the [API contract](../api/README.md) for exact
payload fields and status codes.

## Phase 3 catalog workflows

The React Admin pages at `/app/categories`, `/app/products` and `/app/suppliers`
reuse the existing Axios client, in-memory Zustand session, React Query cache,
protected routing and Tailwind components. React Hook Form and Zod validate
forms; FastAPI remains authoritative for validation and permissions. Lists use
server-side search, filtering, allowlisted sorting and bounded pagination.
Catalog cache keys include session and store identity. Logout cancels pending
writes and clears private query data; stale mutation completions cannot update
a later session. Edit forms wait for a fresh detail request before mounting.

FastAPI routes delegate to catalog services. Each operation verifies current
membership and derives store scope on the server. Counts and list results share
that scope; foreign record IDs return the same 404 as missing records. ADMIN
can manage all three catalogs and request real active dashboard counts.
CASHIER can read active products/categories only, with no management UI or
supplier/summary access. Existing authentication and account services are reused.

Product writes use Decimal values and current-store categories. Existing unique
constraints enforce store-local category names, SKUs and non-null barcodes.
Supplier writes serialize on the store row to enforce the documented normalized
contact-tuple duplicate policy without a schema change. Failed transactions roll
back and errors exclude SQL internals. DELETE only sets `is_active=false` and
retains references and uniqueness; it never changes inventory quantities.

The dashboard queries actual active category/product/supplier counts. Minimum
stock remains configuration for future reorder logic. No current stock, sales,
revenue or forecasting values are fabricated. Phase 3 adds no migration; applied
revision `20261030_01` and all eight model definitions remain unchanged.

## Phase 4 inventory transactions

Revision `20261031_01` only adds `stock_receipts`, `stock_receipt_items` and
`stock_adjustments`. Composite foreign keys enforce store ownership of suppliers,
products, batches and actor memberships. New document tables store immutable
display snapshots and per-store idempotency keys/payload hashes. The original
eight tables and applied initial migration are unchanged.

The authoritative FastAPI inventory service locks the store row before writes,
then affected products/batches. This serializes absent-key decisions and physical
quantity mutations per store. MySQL unique keys back idempotency; replay reads
use current locking reads, including child rows, to avoid stale REPEATABLE READ
snapshots. A complete receipt or adjustment commits all document, batch and
movement writes together; exceptions roll the transaction back.

Each receipt line creates a separate physical batch and positive movement linked
to its receipt. Unit purchase costs remain historical. Manual deductions lock
batches and use deterministic physical FEFO, or an explicit owned batch. Positive
adjustments create a new adjustment-origin batch. Original received quantities
remain unchanged. Every movement records its signed quantity, type, business
reference, batch, user and UTC timestamp. There are no ledger edit/delete APIs;
corrections are explicit, referenced compensating transactions.

Stock uses grouped SQL over batch balances: physical on hand, expired before the
store's local date, and sellable excluding expired. Expiry today is still eligible;
undated batches sort last in the reusable sellable FEFO planner. Calendar expiry
does not mutate inventory. Low/out alerts are computed on demand. Read-only
reconciliation compares each batch balance with its ledger sum and reports
unbatched movements without automatically repairing data.

React inventory pages reuse the original API client, auth/session guards, query
cache, form framework and styling. Confirmed receiving/adjustment intents retain
the same normalized payload and idempotency key for uncertain retries. Successful
writes invalidate affected inventory, catalog and dashboard data without a full
reload. ADMIN manages inventory; CASHIER only reads permitted active-product
stock and product-scoped batches. Express and Redis retain their existing roles;
no inventory logic is duplicated in Node or moved to a scheduled job.

## Phase 5 bounded import pipeline

Revision `20261101_01` adds five tables: `dataset_imports`,
`dataset_import_rows`, `dataset_import_errors`, `import_column_mappings` and
`historical_sales`. The prior eleven tables and applied migrations remain
unchanged. Composite foreign keys enforce import/product/actor ownership;
indexes serve store-scoped history, row errors and daily product analytics.

```mermaid
flowchart TD
    Admin[Verified current-store ADMIN] --> Upload[Bounded CSV/XLSX upload]
    Upload --> Validate[Content and schema validation]
    Validate --> Staging[MySQL staging: original rows, normalized rows, errors, revision]
    Staging --> Review[React mapping, resolution and preview]
    Review -->|Save mapping and revalidate| Staging
    Review -->|Explicit confirmation of reviewed revision| Commit[Locked MySQL transaction]
    Commit --> Catalog[Existing catalog services]
    Commit --> History[Provenanced analytical historical sales]
    Commit --> Complete[Completed import and counters]
    History --> Analytics[Read-only observed daily aggregates]
    Analytics --> Dashboard[Real dashboard counters and history chart]
```

All import reads and writes require ADMIN and derive store scope from the
existing current-membership dependency. CASHIER receives 403. The browser uses
the existing Axios client, session/store query keys and guarded routes; no
parallel authentication system or API client was introduced. Delayed responses
cannot populate a different session. Confirmation captures the saved reviewed
revision; unsaved mapping changes cannot commit.

An ASGI guard bounds actual upload-body bytes before multipart parsing. CSV
uses explicit UTF-8 text and comma quoting, without dtype inference. XLSX ZIP,
XML, physical worksheet coordinates and selected-part bounds are checked before
bounded OpenPyXL iteration. Formulas, macros, external content and unsafe
structures are rejected. No uploaded filename becomes a filesystem path. The
server retains parsed source values and provenance in MySQL, without retaining
or serving raw files. Default limits are 50 MiB, 5,000 nonempty rows, 100 columns
and 4,000 characters per cell. Processing is synchronous; Redis/Celery do not
execute an import worker or scheduled job.

Upload and mapping write staging only. Catalog confirmation reuses the existing
writers with commit deferred into the import transaction. Approved category
creation, selected catalog/history writes and completed status commit together.
Store-first locking serializes same-store writes; current locking reads and a
persisted preview hash detect changes since review. A changed preview increments
its revision and requires another administrator review. Database failure rolls
back all business changes; safe failure recording rechecks state so it cannot
overwrite a concurrent completion, cancellation or newer mapping.

File SHA-256 links repeated uploads within store/type. Historical sales also use
the case-sensitive unique identity
`(store_id,source_system,invoice_number,line_number)`: matching repeated lines
skip, changed values conflict, and completed confirmation retries reuse the
original result. Source system, imported-history kind, import ID, row number,
original identifiers and store-local sale day preserve provenance. Catalog keys
follow the actual MySQL collation; numeric identifiers remain strings.

Historical sales are analytical records. They never call inventory writers,
deduct batches, create receipts or emit stock movements. Phase 8 cash POS events
use a separate POS_LIVE namespace, never copy into historical_sales and do not
silently change the Phase 6/7 history adapter. A future source merge must define
reconciliation/deduplication before combining history. Decimal quantities and money remain exact through persistence/API
totals; the chart plots observed units only. Daily reads never manufacture
missing dates or forecasts.

The existing Favorita ZIP has family-level benchmark data and remains outside
operational imports. [Its inspected schema and isolated benchmark implementation](../datasets/favorita.md)
explain why it cannot become fabricated SKU transactions.

## Phase 6 inactive ML experiments

Revision `20261102_01` adds only `ml_training_runs`, `ml_model_versions` and
`ml_evaluation_results`; nineteen application tables now share the existing
MySQL schema. Composite foreign keys bind runs, models, evaluations and their
initiating administrator to the current store. The original sixteen tables and
three applied migrations are preserved. Model activation is constrained to
`EXPERIMENTAL_NOT_ACTIVATED`; no forecast, reorder or inventory mutation APIs
are introduced.

Two adapters have separate lineage. Favorita streams the existing ZIP in bounded
50,000-row CSV chunks and writes a checksummed derived four-series cache beneath
ignored `data/processed/benchmarks/favorita`. It retains external store/family
identity and never creates operational products, receipts, suppliers or sales.
The other adapter reads only the authenticated store's `IMPORTED_HISTORY` sales
and aggregates exact Decimal quantity by product/local date before converting
to float64 for ML. It fingerprints source identities and provenance. No missing
date is interpreted as zero. Current categories are excluded from historical
features because historical as-of category snapshots do not exist.

Dataset eligibility and immutable source fingerprints are reviewed before an
administrator queues one experiment. Each request key represents one exact
intent; retries return the durable run, while a changed body conflicts. A unique
nullable MySQL active slot permits one globally queued/running experiment across
API processes. Queue failure records a sanitized durable failure without
overwriting a concurrent worker claim. Redis is a broker, not the source of job
truth; MySQL holds stage history, timestamps, errors and results.

The dedicated `smartstock_ml` worker rechecks current administrator permission
and dataset fingerprint before extraction. A MySQL connection-owned execution
lock, per-run claim token and heartbeat fence duplicate tasks and stale workers.
Extraction connections use MySQL `TRANSACTION READ ONLY`; progress/results use
separate write sessions. A fresh read transaction rechecks source lineage before
registration. No training path calls operational writers. Explicit stale
recovery takes the same execution lock, refuses a live worker, and fails only
expired runs visible to that administrator. It never retries automatically.

Seven-day fixed-origin recursive backtests use two expanding validation origins
and one later test origin. Encoders and fits see dates at or before their origin;
lags/rolling windows see strictly earlier values. Later forecast steps use prior
predictions, never future actual sales. Three baselines compete with bounded CPU
XGBoost; lowest pooled validation MAE selects the candidate before test scoring.
MAE, RMSE, WAPE and signed bias are persisted overall and by series. All
candidates share the same observed-label mask; missing labels are not invented.

Artifacts are atomically published into run-owned `favorita/<run_id>` or
`stores/<store_id>/<run_id>` namespaces. Native XGBoost JSON and a controlled
checksummed JSON manifest carry features, encoders, configuration, dependencies,
lineage, splits and metrics. No pickle/Joblib upload or arbitrary artifact path
is accepted. Model metadata and evaluation JSON commit with COMPLETED state in
one transaction. A failed final registration can leave an inactive unregistered
artifact for operator inspection; it cannot activate a model or modify stock.

ADMIN React routes at `/app/ml`, `/app/ml/train`, `/app/ml/runs`,
`/app/ml/runs/:runId` and `/app/ml/models` reuse authentication, Axios, scoped
React Query and accessible existing components. CPU confirmation captures the
reviewed fingerprint/request key; uncertain retries retain that intent. Polling
shows persisted stages without estimated percentages. Backtest charts show one
historical series/origin, with accessible observed-value tables. CASHIER access
is denied by both UI routes and FastAPI. Private store runs are store-scoped;
public-benchmark runs also require their initiating administrator, preventing
another administrator's experiment from leaking through IDs or list APIs.

Windows uses one `solo` development worker and one XGBoost thread. This is not a
production Celery deployment. There is no scheduler, operational forecast,
automatic activation, replenishment action or claim to estimate latent demand.
See [Phase 6 verification and limitations](../phase-6.md).

## Phase 7 reviewed store serving and coverage snapshots

Phase 7 preserves the Phase 6 experiment boundary and adds a separate deployment
lifecycle. FastAPI remains the only business-data authority. Express receives
no forecasting, catalog or stock arithmetic. React calls the existing `/api`
proxy; the real `smartstock_ml` Celery worker processes explicitly requested
deployment refits alongside the existing experiment tasks.

```text
React ADMIN workspace
  |-- historical ML experiments --> existing evaluated, inactive versions
  |-- reviewed release request --> FastAPI --> MySQL durable release intent
  |                                      |--> Redis / smartstock_ml queue
  |                                              |--> Celery solo CPU refit
  |                                                      |--> immutable release files
  |                                                      |--> READY metadata
  |-- explicit activation -------> FastAPI --> transactional activation audit
  |-- seven-day generation ------> FastAPI --> verified source/model snapshot
  |                                              |--> immutable forecast + points
  |-- coverage review -----------> FastAPI --> existing inventory authority
                                                 |--> read-only expiry-aware snapshot
```

Additive revision `20261102_02` creates `ml_model_releases`,
`ml_model_activation_events`, `ml_forecast_runs`, `ml_forecast_points` and
`ml_reorder_assessments`. There are twenty-four mapped application tables plus
Alembic's version table. Composite store foreign keys protect releases, source
evaluations, actors, forecasts, products and assessments. The original nineteen
tables and Phase 6 inactive-model constraint remain unchanged.

The release service requires a completed own-store seven-day evaluation, the
same exact source fingerprint, all active catalog identities, full observed
calendar coverage and frozen validation-selected candidate. Fixed pooled and
per-product error/bias gates and explicit administrator review precede queueing.
The configured policy is saved with the intent and rechecked by the worker.
Public store/family artifacts cannot be promoted; the original empty store
cannot acquire a fabricated model or forecast.

CPU admission uses a connection-owned MySQL named lock shared between the
existing experiment service and releases. The worker independently holds the
existing exclusive ML execution lock, claims a token, heartbeats durable state
and rechecks the current ADMIN membership. Initial source extraction runs in a
MySQL read-only transaction. Final registration obtains the store lock and
current source/catalog reads, refusing a changed fingerprint. Explicit stale
recovery requires an expired lease and an unowned execution lock; no automatic
retraining or scheduler is introduced.

The pure serving module reuses Phase 6 feature names, calendar transformations,
training-matrix construction and recursive seven-day forecasting. XGBoost
winners are refitted with the evaluated configuration and frozen encoders on
all eligible history through the attested cutoff. Baseline winners retain their
genuine last-value, fixed seven-day mean or seasonal rules. A saved backtest-fit
model is never silently treated as a current full-history deployment artifact,
and old validation/test predictions are not recomputed during refitting.

Each release has a new namespace
`releases/stores/<store_id>/<release_id>/`, distinct from Phase 6 directories.
Its immutable manifest hashes an exact source snapshot and optional native
XGBoost JSON, records schema/code/dependency versions, configuration, encoders,
cutoff and QA, and is published atomically without overwrites. Baseline releases
have no fake native model. Loaders reject traversal, symbolic links, altered
hashes, foreign ownership, schema/runtime incompatibility and unknown encoder
codes. No caller-selected filesystem path, pickle or Joblib upload is accepted.
Failed final registration can leave an inactive unregistered artifact for
operator inspection; it grants no serving permission.

Activation is a second explicit ADMIN operation after READY. Store-row locking
plus a unique nullable store/horizon slot permits one ACTIVE release. Audit
events preserve ACTIVATE, DEACTIVATE and SUPERSEDE actions with actor/reason and
request intent. Prior releases remain available for eligible, explicit rollback.
GET requests do not mutate activation or retrain stale releases.

Operational commands require a current offset-aware as-of timestamp and
store-local yesterday as a fully observed cutoff. The next seven literal dates
start after that cutoff; the first can be today. Every active SKU must have
contiguous observed labels; missing days are unknown, never fabricated zeros.
Phase 5 cannot currently express confirmed zero-sales days through positive
transaction lines, so intermittent products may remain ineligible. Category
as-of metadata remains omitted as a feature. New history/catalog identities or
an aged cutoff mark a release stale; unrelated inventory changes do not.

Bounded synchronous inference verifies release/source bytes and uses twenty
ordered features with frozen encoders. At later horizon steps, lag and rolling
windows use earlier predictions rather than future actual outcomes. Outputs
must be finite, are clipped nonnegative and rounded half-up to Decimal(14,3)
strings at persistence/transport boundaries. A forecast run and its seven
per-product points commit atomically. Completed snapshots are immutable and
idempotent under the exact reviewed intent, including after restart.

Reorder review reads initialized stock through the existing inventory service
and snapshots the real owned batches. An expiry-aware FEFO simulation counts
each daily shortage once, discards unused balances after their expiry day,
and adds only the missing end-of-window safety quantity before upward rounding
to an explicitly supplied unit increment. Unknown lead/review/safety/unit-step,
unknown stock, stale source or insufficient seven-day coverage refuses a
quantity. Conservative full-day planning requires explicit acknowledgement;
unknown inbound supply is excluded. Saved assessments are provisional manual
review and never create purchases, receipts, adjustments or movements.

ADMIN React routes `/app/forecasts`, `/app/forecasts/:forecastId`, `/app/reorder`
and the extended `/app/ml/models` share the existing session-aware Axios client,
Zustand and React Query. Reviewed mutation intents retain stable keys on
uncertain responses and are cleared across logout/store/session changes.
Imports/catalog/stock writes invalidate affected readiness or live-stock views;
saved forecast and assessment values remain immutable. Seven dated estimates
have an accessible table beside their chart. Fourteen/thirty-day choices remain
disabled until separately evaluated; no confidence interval, revenue, latent
demand or automatic ordering claim is introduced.

See [Phase 7 API contracts](../api/README.md#phase-7-reviewed-store-releases-and-seven-day-forecasts)
and [implementation/verification](../phase-7.md).

## Phase 8 cash checkout and return ledger

FastAPI alone owns real POS writes. Express remains an external integration
foundation; future adapters must call the same authoritative API rather than
implementing another stock algorithm. The synchronous checkout path has no
Celery/Redis dependency, so queue availability cannot split a sale from stock.

```mermaid
sequenceDiagram
    participant Browser as Current-store cashier
    participant API as FastAPI POS
    participant DB as MySQL InnoDB
    Browser->>API: Read-only quote (product IDs, exact quantities)
    API-->>Browser: Current prices, exact total, sellable-stock preview
    Browser->>API: Confirm frozen key, reviewed prices/total, cash tender
    API->>DB: Lock store; recheck live identity; check operation key
    alt Identical committed key
        API-->>Browser: Return frozen original receipt without rechecking stock/price
    else New intent
    API->>DB: Lock sorted products then FEFO batches; validate current price/stock
    API->>DB: Insert sale/items/allocations, negative SALE movements, decrement batches
    API->>DB: Commit all rows together
    API-->>Browser: Frozen original receipt
    end
    Browser->>API: ADMIN reviewed partial/full return with separate operation key
    API->>DB: Lock store/sale/products/batches and original return entitlements
    API->>DB: Append cash refund/lineage; optional eligible positive RETURN movements
    API->>DB: Commit together; preserve all completed sale/audit rows
    API-->>Browser: Return record; GET receipt adds linked evidence and net values
```

Revision `20261107_01` follows `20261102_02`, adding six tables:
`pos_sales,pos_sale_items,pos_sale_batch_allocations,pos_returns,
pos_return_items,pos_return_allocations`. Two nullable allocation hooks on
`stock_movements` add direct composite store/product/batch lineage without
changing old movement values. There are now thirty application tables. The
ledger depends on allocations, allocations on original items/batches, and
items on documents; no foreign-key cycle is introduced. Unique operation keys,
receipt numbers, allocation identities and signed movement checks provide
database fences in addition to service validation.

Writers share Phase 4's store-first lock, then deterministic product-ID and
batch FEFO order. Fresh current locking reads avoid an authentication-created
older MySQL repeatable-read snapshot after waiting for another transaction.
FEFO preserves expiry-today eligibility, batch-ID ties and no-expiry last.
All-or-nothing persistence prevents partial multiline checkout. Codes 1205/1213
retry at most three complete transactions with rollback/revalidation; other
errors do not silently retry. Browser disabling and in-memory locks are not
the correctness boundary.

Unposted carts can be discarded; completed sales are immutable. Server-priced
cash PKR is the only payment policy, with explicit zero development tax and no
discount/surcharge/card gateway. Reviewed price/total conflicts require another
cashier confirmation. Three-decimal quantity and two-decimal money validation,
per-line half-up rounding and bounded exact Decimal totals preserve fractional
units. Tender/change is transparent cash evidence, not provider authorization.

ADMIN returns append original sale/allocation lineage. Cumulative quantity
and proportional refund deltas conserve sold entitlement and the final cent,
including nonrestocked damaged returns and concurrent administrators. Eligible
physical restoration requires explicit SELLABLE condition and valid original
batch capacity; financial-only returns create no fake inventory increase.
Existing reconciliation sums signed SALE/RETURN movements with all Phase 4
movement types. No old inventory/document/model snapshot is rewritten.

POS_LIVE sale/line identities and store-local event dates remain separate from
IMPORTED_HISTORY's source-system/invoice/line namespace. Summary gross/net units
and value use actual sale and return event dates; absent dates are omitted.
Phase 6/7 source adapters continue to read only their reviewed history. A future
merge must reconcile overlapping transactions and coverage first, never blindly
sum imports with POS dates. No day-close/all-till attestation, invented zero
demand, stockout causal correction or automatic retraining is introduced.

React reuses the memory-only session/store boundary and scoped Query cache.
Checkout keeps an uncertain immutable operation intent for explicit same-key
retry or recovery. Logout/session/store changes clear sensitive memory and
late results cannot populate another session. Sale/return writes invalidate
live catalog/inventory/dashboard/forecast/reorder views; saved outputs remain
unchanged. Cross-tab stock notices carry store identity only and cause scoped
refetching, with no token/receipt transport. CASHIER sees its own receipts;
ADMIN alone has return controls and all-store POS summaries.

See [Phase 8 API contracts](../api/README.md#phase-8-cash-pos-and-audited-returns)
and [implementation/verification](../phase-8.md).

## Phase 9 source quality, evidence and disconnected previews

FastAPI adds an ADMIN-only, current-store quality layer over existing immutable
facts. Imported history remains owned by the Phase 5 importer; POS sales,
returns, original allocations and physical stock remain owned by Phase 8/4.
Quality services never copy POS items into `historical_sales`, edit source
invoice identities, return a sale, change a refund cent, alter FEFO allocations
or update a batch balance. Express and the existing ML worker are unchanged.
No scheduled job, background synchronization or additional Celery dependency
is introduced for these APIs.

Revision `20261108_01`, after `20261107_01`, adds eight quality tables:

- `sales_source_registry` and immutable `sales_source_events` name stable
  source identities, scope, classification and versioned policy.
- `sales_day_coverage` and immutable `sales_day_coverage_events` retain the
  current local-day review plus every prior actor/evidence/state revision.
- `sales_overlap_cases` and immutable `sales_overlap_resolutions` retain
  conservative candidates and explicit inclusion/exclusion decisions.
- `sales_training_preview_snapshots` retain bounded normalized observations,
  policy/coverage fingerprints and checksums.
- `sales_quality_write_intents` atomically retain operation digests and
  original audited responses for durable retry.

There are thirty-eight application tables. The only supporting change to an
existing table is the additive unique key
`historical_sales(id,store_id,product_id)`. Composite restrictive foreign keys
link each overlap to an imported fact and POS item in the same store/product.
Actor references use current-store memberships. No old column value or applied
migration is rewritten, no fact/audit cascading deletion is added, and startup
still performs no DDL. Downgrade refuses populated quality/audit tables.

```mermaid
sequenceDiagram
    participant Admin as Current-store ADMIN
    participant API as FastAPI quality service
    participant DB as MySQL InnoDB
    Admin->>API: GET day/range evidence and current fingerprints
    API->>DB: Bounded read-only source facts, policies and review history
    API-->>Admin: Separate source observations, candidates and coverage warnings
    Admin->>API: Explicit review key, expected version, fingerprint and evidence
    API->>DB: Clear prior auth snapshot; lock existing store row first
    API->>DB: Fresh current user/store/membership authorization
    API->>DB: Check durable intent, source fingerprint and review version
    alt Same operation key and identical content
        API-->>Admin: Original audited response; no state reapplication
    else New valid review
        API->>DB: Append event/decision and intent; update quality current pointer
        API->>DB: Commit quality rows together
        API-->>Admin: Saved evidence and audit version
    end
    Admin->>API: GET current day or saved preview
    API-->>Admin: Derived stale state without mutating facts or prior evidence
```

Review writes share the existing store-first lock used by POS, imports and
inventory. Primitive actor/store IDs are captured before clearing the auth
transaction's earlier repeatable-read snapshot. Current identity locking reads
then revalidate active ADMIN access. Under the store lock, facts, policy and
review versions are read afresh; a source write committed before lock
acquisition causes `SOURCE_STALE`, while a later write makes saved coverage
stale on subsequent reads. Immutable events and durable intent results commit
in the same transaction. Only MySQL deadlock/lock-timeout codes 1213/1205 retry,
at most three whole transactions. UI disabling and in-process locks are not
the concurrency boundary.

GET never seeds registry entries, persists candidates, appends stale events or
repairs operational rows. Discovered TEST/DEMO feeds stay TEST/UNVERIFIED.
Explicit scan is an audited POST. Same product/day, quantity or price supports
only a possible overlap; even a verified external-to-POS receipt namespace
mapping still needs an ADMIN decision. Stable candidate identities are derived
from the store and immutable imported/POS item IDs. Source invoice namespaces
are never treated as globally interchangeable.

Preview exclusions apply once to each immutable fact. Duplicate-connected
components cannot retain multiple representations, and conflicting decisions
block aggregation. Two retained imported source namespaces on one product/day
also block aggregation because no import-to-import decision workflow exists
in this phase. Split/aggregated representations can remain review-required;
the system does not guess a transaction merge. Reconciliation displays imported
gross, POS gross and return-event units/refunds separately. It publishes no
trusted automatic blended total. Source facts and financial receipts remain
independently auditable regardless of an analytics exclusion.

`SOURCE_COVERAGE` is reviewed evidence about expected registers/feeds, not
record presence. VERIFIED_COMPLETE requires a prior store-local day, every
required/observed source accounted for, verified scope-matching export/close
references, no known interruption and no unresolved candidate. This records
operator evidence; Phase 9 does not manufacture a register settlement ledger.
Closed days remain distinct from open zero-sales days. Exact date boundaries
use the store timezone, with the established Asia/Karachi fallback.

A product/date VERIFIED_ZERO additionally requires explicit historical
applicability in `applicable_product_ids` and no actual positive source fact.
Current catalog presence, a missing row or an analytics exclusion cannot
supply a historical zero. Unknown product scope, missing/partial evidence,
unresolved overlap, closed days and excluded positive observations remain
null/blocked where appropriate. Positive observed facts retain their original
lineage; inactive/currently renamed products do not erase POS SKU snapshots.

Coverage stores the reviewed source/policy fingerprints. Later source facts,
relevant stock/product context, policies or overlap decisions produce a
derived STALE state without overwriting prior evidence. Explicit reopen adds
another immutable event. Saved previews additionally fingerprint coverage
versions, so day review/reopen also stales a snapshot. Original intent replays
remain original audited responses; clients refetch GET state to display current
staleness. Detail embeds the latest twenty events with total/path metadata;
three read-only audit endpoints expose the complete history with pagination.

Analyses are bounded to 31 days, 5,000 source facts, 100 products, 1,000 preview
cells/candidate pairs and 20 selected sources. Oversized analysis refuses
rather than silently truncating source evidence or filling missing dates.
The normalized snapshot contract is `smartstock.observed-sales.v1`, with
`target_kind: OBSERVED_SALES`, `returns_policy: SEPARATE_RETURN_EVENT_DATE`
and `training_connected: false`. Three-decimal observed gross quantities are
aggregated with Decimal; return events remain separate on their actual date.
Source, selected-policy, coverage and content fingerprints make a snapshot
auditable. The content checksum covers canonical normalized JSON before its
database identity/timestamp/checksum fields are added; later GET-derived stale
fields do not alter the frozen saved content.

Inventory evidence is context only: UNKNOWN/PARTIAL tracking, observed damage
or expiry-disposal movements and explicit prehistory warnings. Neither dated
movements nor current balances establish historical opening stock, all-day
availability, exact stockout duration or counterfactual customer demand.

The Phase 6 PUBLIC_FAVORITA and STORE_HISTORY adapters are unchanged, including
the historical inactive public benchmark artifacts. Phase 7 still supports
only its reviewed evaluated seven-day source path. A quality preview, even
`ELIGIBLE_PREVIEW_ONLY`, does not initiate training, change release eligibility
or activate a forecast. POS-source training requires a later independently
reviewed, explicitly opted-in adapter with demonstrated coverage and no double
counting. No 14/30-day support or automatic latent-demand correction is claimed.

See [Phase 9 API contracts](../api/README.md#phase-9-audited-sales-source-quality-and-disconnected-previews)
and [implementation/verification](../phase-9.md).

## Phase 10 explicitly reviewed observed-sales evaluation

The new `reviewed_sales` origin is an explicitly selected, separately approved
observed-sales dataset. The existing `load_store_history` extractor and public
Favorita source retain their original semantics. Phase 9's immutable previews
keep their 31-day limit and `training_connected:false`; Phase 10 does not edit
old snapshots or promote them with a flag. It assembles a new finite declared
product/source scope using bounded Phase 9 reconciliation and day evidence.

```mermaid
flowchart TD
    Admin[Current-store ADMIN] --> Assess[Explicit finite-scope assessment]
    Facts[Native immutable imports / POS gross / separate returns] --> Assess
    Evidence[Reviewed source policy, overlap decisions and daily coverage] --> Assess
    Assess --> Blocks[Exact 31-day blocks and complete selected product/date grid]
    Blocks --> Manifest[Immutable manifest and canonical content hashes]
    Manifest --> Approval[Separate ADMIN evidence and unit acknowledgement]
    Approval --> Submit[Separate pinned-dataset evaluation request]
    Submit --> Queue[Existing Redis / Celery ML queue]
    Queue --> Gates[Fresh provenance, current ADMIN, native approval link]
    Gates --> Evaluation[Existing leakage-safe baselines / CPU XGBoost]
    Evaluation --> Inactive[Immutable experimental model and backtest metrics]
    Inactive --> Refusal[REVIEWED_RELEASE_UNSUPPORTED]
    Legacy[Unchanged legacy store_history] --> Existing[Existing reviewed Phase 7 release / activation / seven-day inference]
```

Revision `20261110_01`, after `20261108_01`, creates seven tables:
`ml_reviewed_datasets`, `ml_reviewed_dataset_sources`,
`ml_reviewed_dataset_products`, `ml_reviewed_dataset_blocks`,
`ml_reviewed_dataset_events`, `ml_reviewed_dataset_write_intents` and
`ml_reviewed_dataset_training_links`. Same-store restrictive foreign keys bind
datasets, selected native sources/products, actor memberships and actual training
runs. Immutable blocks contain derived Decimal cells and native fact/review/
decision references; they do not become a second operational transaction store.
ASSESS, APPROVE and TRAIN_SUBMIT append audit events; durable actor/store intents
freeze original audited retry responses. The original approval version remains
the training link's authority as later submission audit versions accumulate.

The only old-schema changes are two narrowly extended ML-origin CHECKs, adding
`reviewed_sales` to the existing run/model origin allowlists. Existing origin
columns remain sixteen characters and original values are unchanged. There are
forty-five mapped application tables. Upgrade checks unexpected names/origins;
downgrade refuses populated reviewed metadata or existing reviewed-origin
runs/models. Startup performs no DDL and no old migration is edited.

The declared horizon is at most 366 days with at most twenty selected products
and sources, 50,000 total source facts and a 16 MiB complete manifest bound.
Deterministic 31-day tiling preserves Phase 9's per-window 5,000 facts, 1,000
cells/candidates and bounded catalog. A 140-day scope produces exactly
31+31+31+31+16 days. Every selected product/date cell must exist exactly once,
including explicit refusal/null cells; no missing seam or overflow is silently
truncated. Block and aggregate hashes are independently recomputed before use.
Complete lineage and blockers are paginated independently of summary cards.

Only fresh VERIFIED_REAL enabled sources can qualify. TEST/DEMO/benchmark names,
unverified sources, incomplete/stale/closed/current/future days, unresolved or
contradictory overlap, ambiguous imported namespaces, absent historical
applicability and unknown labels cannot enter real training. Each zero still
needs complete OPEN prior-day evidence, explicit product applicability and no
positive fact. Duplicate-connected components and explicit exclusions retain
their Phase 9 meaning. Returns remain separate on their event date; observed
gross labels never become negative refund-adjusted demand. Inventory warnings
remain UNKNOWN/PARTIAL context rather than reconstructed lost demand.

Selected SKU/unit identity is frozen with a per-product external evidence
reference and separate approval acknowledgement. Native POS snapshots must
agree; historical import normalized product/SKU provenance must agree too.
Historical imports have no native unit snapshot, so current unit alone is not
proof. Renamed identities, changed units and edited/missing lineage cause
refusal or staleness instead of silently combining unlike labels. Exact Decimal
strings remain persisted; float64 conversion is explicit at the existing ML
feature boundary.

Writers acquire the existing store row, current identity locks and all bounded
catalog products in deterministic order before a consistent-read snapshot.
This also protects against legacy catalog updates, which lock Product directly.
Intent lookup uses a current locking read. Assessment/approval and training
admission use optimistic audit versions, source/content hashes and bounded
1205/1213 whole-transaction retries. Original intent replay never reapplies an
old approval or starts another run. Dataset/run/link/submission intent commit
together before dispatch to the existing CPU queue.

Workers pin dataset ID/hash from immutable run provenance; they never choose
the latest approved dataset. Admission, claim, extraction, publication and final
registration recheck current ADMIN authority and fresh source/coverage policy.
Publication holds Store/catalog/Run fences through immutable artifact creation;
SAVING progress is persisted before that guard to avoid a cross-session
heartbeat/Run-lock cycle. Final registration revalidates native approval linkage.
Changed evidence fails safely; old dataset/model/forecast snapshots are never
retargeted. Reviewed artifacts reject symlink/junction paths and verify hashes,
dependencies, ordered features and pinned dataset identity.

Evaluation reuses the existing twenty ordered features, lag-28 fit windows,
30/90-day baseline/XGBoost minima, two chronological validation origins, an
untouched later test origin and validation-MAE candidate selection. The preferred
history is 140 contiguous reviewed dates. No minimum is reduced to make a store
qualify. Source-quality eligibility does not guarantee model accuracy, and
synthetic/public benchmark metrics never become genuine owner-store accuracy.

The reviewed origin is **evaluated only**. Phase 7's existing source loader,
release manifest/refit/inference identity and active-catalog semantics remain
legacy-store-history-specific. Broadening that boundary safely requires a
separate reviewed change; Phase 10 explicitly returns
`REVIEWED_RELEASE_UNSUPPORTED` before new reviewed release mutation. The old
seven-day release, separate activation, forecasts and stock assessments remain
unchanged. There is no automatic activation, 14/30-day horizon, procurement,
stock update, scheduled work or external connector.

See [Phase 10 API contracts](../api/README.md#phase-10-approved-reviewed-sales-datasets-and-evaluated-training),
[backend development](../../python/README.md) and
[implementation/verification](../phase-10.md).
