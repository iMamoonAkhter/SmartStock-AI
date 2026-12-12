# SmartStock AI frontend

React JavaScript / JSX, Vite, Tailwind CSS, Axios, React Router, Zustand, TanStack Query, React Hook Form, Zod, Lucide, and Sonner. Use the existing installed dependencies.

From Git Bash at the project root:

```bash
cd frontend
npm run dev
```

Run one Vite server on port 55173; reuse a healthy instance or stop it before starting another. Windows reserves the default port 5173 on this host. On 2026-11-07, the owner authorized private `.env` settings for frontend port 55173 and FastAPI port 18000, with the matching loopback proxy and CORS origins. Open `http://localhost:55173`. Start FastAPI on port 18000 and the integration service on 3001 using the root README. Vite proxies `/api` to FastAPI and `/integrations` to Express, removing the latter prefix. Windows settings and portable source defaults remain unchanged.

Routes:

- `/app/pos`: ADMIN/CASHIER cash checkout with exact SKU/barcode Enter input, scanner queue, manual search, fractional quantities and explicit fresh-price review.
- `/app/pos/sales`: current-store completed cash receipts; CASHIER sees only their own receipts.
- `/app/pos/sales/:saleId`: receipt, print layout, immutable FEFO references and linked cash refunds; ADMIN has the controlled return form.
- `/app/pos/summary`: ADMIN observed POS event-day/product aggregates; imported historical sales remain a separate source.
- `/login`: real FastAPI authentication with email, password, and store code.
- `/app`: authenticated workspace; administrators see actual active product, category, and supplier counts from `/api/dashboard/summary`. Administrators also see real inventory low/out-of-stock, expiry, and receiving statistics. Cashiers can open the read-only stock workspace without requesting admin metrics.
- `/app/products`: ADMIN-only product listing, search, category/status filters, sorting, pagination, creation, editing, details, and deactivation confirmation.
- `/app/categories`: ADMIN-only category listing and management.
- `/app/suppliers`: ADMIN-only supplier contacts, details, and management.
- `/app/inventory`: authenticated stock overview. ADMIN sees real inventory statistics, recent immutable movements, and a read-only reconciliation check. CASHIER sees active product stock only.
- `/app/inventory/batches`: physical batch balances and expiry states. CASHIER must choose an active product and uses the product-scoped API without supplier details.
- `/app/inventory/receive`: ADMIN-only multi-item receiving form, exact cost preview, explicit confirmation, and receipt result.
- `/app/inventory/receipts`: ADMIN receiving history, original line costs, and receipt-to-movement references.
- `/app/inventory/movements`: ADMIN immutable ledger with product, type, batch, user, date, search, and pagination filters.
- `/app/inventory/adjustments`: ADMIN count corrections, damage, expired disposal, and compensating movement references, with explicit confirmation.
- `/app/inventory/alerts`: ADMIN real low/out-of-stock and expiry windows (3/7/30 days, expired, and no expiry).
- `/app/imports`: ADMIN import type selection and recent persisted imports.
- `/app/imports/products`, `/app/imports/suppliers`, `/app/imports/sales`: upload CSV/XLSX files and download demonstration templates.
- `/app/imports/history`: paginated import history with persisted status filters.
- `/app/imports/:importId`: explicit mapping review, saved row preview, validation errors, product/category resolution, confirmation, cancellation and completion summary.
- `/app/ml`: ADMIN dataset audit, true counts, provenance and training eligibility.
- `/app/ml/train`: ADMIN reviewed CPU experiment with a seven-day evaluation horizon and a bounded development preset.
- `/app/ml/runs`: ADMIN persisted training history and real worker status.
- `/app/ml/runs/:runId`: ADMIN stages, runtime, validation/final-test candidate metrics, per-series results and bounded actual-versus-predicted backtest observations.
- `/app/ml/models`: ADMIN evaluation versions, separate Celery deployment refits, saved release QA and explicitly reviewed activation/deactivation. Public benchmarks cannot be activated for store SKUs.
- `/app/forecasts`: ADMIN genuine store readiness, active release, complete-day attestation, seven-day generation and saved snapshots. Fourteen/thirty-day options remain disabled.
- `/app/forecasts/:forecastId`: ADMIN dated product estimates, live inventory availability, saved lineage, per-product historical error/bias, chart and accessible decimal table.
- `/app/reorder`: ADMIN explicit unknown-by-default assumptions and immutable conservative coverage snapshots; no orders or stock writes.
- `/app/profile`: verified account and current store details.
- `/app/users`: ADMIN-only member list and cashier creation.
- `/app/status`: existing live service connectivity screen.
- `/connectivity`, `/foundation`, `/architecture`: public Phase 1 diagnostics and architecture.

Accounts must be created through the FastAPI initialization utility or the current store's ADMIN workflow. There are no default credentials or public registration. Cashier passwords require 12–128 characters with uppercase, lowercase, a number, and a special character.

The access token lives only in Zustand memory. Reloading the browser requires signing in again. The protected layout verifies `/api/auth/me` before rendering authenticated content and periodically refreshes the identity. Navigation follows the verified current role; backend authorization remains authoritative. Session expiration or HTTP 401 clears the client session and query cache. HTTP 403 shows access denied without signing out. Delayed failures from a previous session cannot clear a newer session. Logging out clears client memory; it does not revoke an already issued server token.

Tests use mocked HTTP responses only inside unit tests. The application has no mock login, sample business statistics, or persisted tokens.

Catalog forms reuse the existing Axios client and authentication system. Lists, details, and dashboard counts are fetched from FastAPI; writes invalidate their session/store-scoped query caches. Navigating away aborts pending form requests, and delayed responses cannot announce success or refill caches after logout or a store/session change. Dialogs support keyboard focus trapping, Escape, and focus restoration. Success and error notifications use a single Sonner toaster.

Money and minimum stock use validated decimal strings, never floating-point arithmetic. PKR display formats exact values using integer parts. SKU is trimmed and uppercased; barcode stays text and preserves leading zeros. Blank optional fields become null. Product forms fetch every category option page, allow active categories for new selection, and preserve the context of an existing inactive category when editing. Category filters also include inactive categories. Minimum stock is compared with real sellable stock. Product lists use one grouped inventory request for the current page and expose stock, batches, receiving, and movement links; product details load actual balances. Stock quantities are never editable product fields. Deactivation preserves records and their historical references. Inactive records can be reactivated through their edit form.

```bash
npm test -- --maxWorkers=1
npm run build
```

The production bundle expects same-origin reverse proxies for `/api` and `/integrations`. Vite's proxy configuration applies only to development.

Inventory quantity and money inputs remain decimal strings. Receipt previews multiply quantity (three decimals) by purchase cost (two decimals) with BigInt, round each line half up to cents, then sum exact cents. Positive adjustments create a documented adjustment batch; deductions use a selected batch or backend expiry ordering. Expiry today remains sellable in the store timezone, and calendar changes never dispose of goods automatically.

Receiving and adjustment requests capture one immutable intended payload and UUID idempotency key at preview. Retries reuse both exactly, including after navigating away and returning during the same login. Network errors, timeouts, 5xx responses, and unknown conflicts keep the form frozen so an uncertain operation cannot silently become a new request. An explicit insufficient-stock rejection permits returning to edit, correcting the quantity, and previewing a new intent. Successful writes invalidate inventory, catalog, and dashboard caches scoped to the current session/store. Logout, a new session/store, or loss of ADMIN role clears intents; canceled or delayed responses cannot refill caches or show success.

Pending intents are memory only. After a browser reload or sign-out, review receiving/movement history before entering the same operation again; the original request key is no longer available in client memory. Supplier choices load all active supplier pages. Product/batch choices show up to 100 current search matches and support narrowing the search. Natural multiline adjustment notes belong in the reference note; reasons use one line to match backend validation.

Data imports use the existing authenticated Axios client, store/session-scoped
React Query cache and ADMIN route boundary. The upload form reads the server's
actual byte, row and column limits. It accepts CSV/XLSX names, rejects empty or
unsupported selections locally, and relies on the backend to validate actual
content, protected fields, encoding and spreadsheet safety. CSV must have a
header and use UTF-8 (BOM optional), comma separation and normal CSV quoting.
XLSX must be a plain single-sheet workbook; identifiers such as barcodes, phone
numbers and invoices must be stored as text to preserve leading zeros.

Uploading saves staging records only. The next page shows exact source headers
against expected fields, persisted original and normalized row values, row-level
errors and create/update/skip counts. Required mappings must be supplied; sales
require SKU or barcode. The UI never guesses ambiguous aliases. Administrators
can save and apply mappings owned by their current store. Missing category
creation needs an explicit checkbox. Unknown sales products can be mapped to an
existing store product or explicitly rejected, while known disagreeing SKU and
barcode values must be corrected or only one identifier column mapped. Unsaved
resolution choices survive preview pagination; save them to persist the new
revision. Search narrows product choices to the first 100 matching records.

Catalog/supplier policy is explicit: skip existing, update allowed fields or
reject conflicts. Partial import is off by default and is only available for
catalog/supplier files; a partial result is labeled and reports excluded rows.
Historical sales require every blocking error resolved or a row explicitly
rejected. Duplicate source transaction lines are never silently overwritten.
Dates use an explicitly selected ISO `YYYY-MM-DD` or day-first `DD/MM/YYYY`
format. Discounts are line totals, and promotions use true/false or 1/0.

Confirmation is separate from upload and mapping, requires a reviewed saved
revision, and uses a second confirmation dialog. Unsaved mapping changes disable
commit until validated. A timed-out confirmation freezes edits and preserves
the identical revision for retry. Stable server import IDs, saved previews and
idempotent confirmation allow reopening an import after navigation or a browser
restart; sign in again and review its saved status instead of creating a new
upload to recover. Changed-preview conflicts require another review. Canceling
a preview does not modify business records. Completed records cannot be edited
or canceled through the import UI. The backend is authoritative for every state
and role check. No import creates physical stock movements or changes batches.

The dashboard preserves catalog and inventory metrics and adds actual completed
import count, most recent completion, historical record count and failed imports.
Its Recharts line chart uses only observed imported daily sales, with an
accessible value table and an empty state when no history exists. Missing dates
are not fabricated as zero sales. The chart contains historical units, without
forecasts or ML predictions. Samples are downloadable demonstration data, not
actual grocery transactions.

The Phase 6 ML workspace keeps `PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET`
separate from `CURRENT STORE HISTORICAL SALES`. Dataset counts, date ranges,
quality reports, missing-day warnings and eligibility come from authenticated
FastAPI responses. Empty local history is displayed as insufficient data. The
browser never fabricates sales, training progress, accuracy or forecasts.

Starting training requires a second CPU confirmation for one immutable dataset
fingerprint and UUID request key. A timeout or uncertain response freezes that
intent in memory, including when navigating away and returning during the same
login. Review run history and retry the same experiment to recover its saved
result. Definitive rejection allows another reviewed request. Logging out,
changing store/session or losing ADMIN access clears the intent; late responses
cannot navigate or refill a later session's cache. Browser reload still requires
sign-in; review saved runs before submitting another experiment.

Run details poll persisted worker stages every two seconds while active and stop
after completion or failure. There are no estimated completion percentages.
Tables compare last-observed, past-seven-day average, seasonal-naive and XGBoost
only where actually evaluated; a baseline winner remains a baseline winner.
WAPE with a zero actual denominator is explicitly undefined. The accessible
backtest table and chart show saved observed labels from a fixed historical
origin, and the chart selects one series and origin at a time. Missing dates
are never drawn as zero-demand observations. Results remain inactive and do not
change catalog, imports or stock. Start the real Celery worker using the tested
command in the root Phase 6 runbook before queueing an experiment.


Phase 7 operational estimates use only the authenticated store's verified sales
history and an explicitly activated deployment release. The original empty
store displays insufficient data and a genuine sales-import link. Public Favorita
results are always PUBLIC / HISTORICAL / FAMILY LEVEL / 2017; benchmark families
are never treated as store SKUs or current dates. Evaluation versions remain
immutable and inactive; a separate deployment refit preserves their recorded
validation/test evidence. A baseline selected on validation stays a baseline.

Release review requires the complete store-local cutoff and acknowledgement of
baseline comparison, per-product errors, signed bias and stockout limitations.
The real Celery worker reports queued/refitting/ready/failed state; polling has no
made-up completion percentage. Activation/deactivation require a separate reason
and confirmation after QA review. Only seven days are supported.

Generation captures an as-of UTC timestamp, complete-day cutoff, active release,
source fingerprint and UUID. A second confirmation submits this exact request.
Timeouts retain all of these values for identical replay, including navigation
away and back during the same login. Release and activation intents use the same
protection. Reloading or signing out clears memory; review saved server history
before submitting another intent. A newer source invalidates an open review.

Forecast charts use seven real persisted output dates, with an accessible daily
quantity table that keeps Decimal strings. Only the chart converts quantities to
numbers for plotting. Live stock comes from the existing inventory API and
distinguishes an uninitialized balance from known zero sellable stock. Forecast
values remain immutable when receipts, disposals or adjustments occur. Imports,
catalog changes, stock changes and activation invalidate relevant scoped queries;
logout, store changes and loss of ADMIN access clear private caches and intents.

Coverage review defaults lead time, review period, safety quantity and unit step
to UNKNOWN. Explicit zero safety is allowed; fractional units are never assumed
to be whole pieces. Lead plus review may not exceed seven days. The administrator
must acknowledge conservative full-day planning: today's entire forecast is
treated as remaining need, with no fabricated inbound supply or hidden proration.
The server allocates batches in expiry order, counts each daily shortage once,
adds any safety shortfall at the final sellable remainder, then rounds upward to
the explicit unit increment. Missing assumptions, stale forecasts or unknown
stock return refusal reasons and no purchase quantity. All computed values remain
provisional manual review. There is no Place Order action.

## Phase 8 cash POS

The POS reuses authenticated Axios, current membership and scoped Query caches.
The server owns prices, exact totals, local business dates, FEFO allocation,
cash/change, committed receipts and refund limits. Cashier navigation exposes
checkout and own receipts; returns and store-wide sales summary require ADMIN.

Keyboard-wedge scanners enter a text barcode/SKU followed by Enter. Scan text is
bounded to 100 printable ASCII characters, and leading zeros remain text. Empty
scans and key auto-repeat do not add items. A bounded serial queue handles rapid
scan bursts; functional updates merge the same product without stale quantities.
An ambiguous or missing exact match requires manual selection. Manual search
accepts up to 200 printable characters, including Unicode names, and shows the
first 20 results with a narrowing prompt. It never creates a missing product.
Scanner focus returns after acknowledged actions, and inputs have keyboard labels.

Money and quantities stay decimal strings. BigInt previews rounded line cents,
total and change. Quantities support three decimal places; money supports two.
Review fetches fresh server prices and stock, verifies returned identity,
quantity and exact totals, then requires an explicit checkbox and Post cash sale
confirmation. Stock is not reserved; posting rechecks it transactionally. A
definite changed-price rejection allows an explicit edit, fresh quote and another
review. No altered price is silently charged. Phase 8 supports PKR CASH only,
explicit zero-tax local development policy, and no discounts or surcharge.

One immutable payload and UUID are captured per reviewed sale or return.
Timeouts, network/5xx failures, unknown conflicts and unexpected response schemas
freeze the original intent. Retry identical sale/return reuses its exact key and
payload. Look up saved sale searches the durable key; return lookup checks saved
return keys on that receipt. A not-found lookup does not prove an in-flight
transaction failed and does not unlock a new sale. Navigation in the same login
retains the intent. Definitive stock/price/validation rejection permits an
explicit edit-and-review step. A new login/store, logout or verified role change
clears cart/intent memory; old requests cannot refill the next session. Tokens,
carts, cash and operation keys are never stored in localStorage/sessionStorage.
After reload/sign-out, sign in and inspect history before re-entering an uncertain
transaction, because the original client key is no longer in memory.

Independent tabs create independent UUIDs. A successful sale/return invalidates
POS, inventory, catalog, dashboard, forecast live-stock and reorder queries in
the current session/store. BroadcastChannel sends only a store ID and stock-change
notice to refresh another same-store tab, with no cart, tender or token data.
Server locks and idempotency remain authoritative when browser notifications are
unavailable. Catalog/import/stock edits invalidate POS queries too. Saved Phase 7
forecasts and assessments remain immutable; later stock activity requires a new
explicitly reviewed coverage assessment.

Print receipt opens the browser print dialog for a committed server receipt.
Print CSS hides navigation/actions and includes original items, cash/change and
linked refunds. No printer driver or receipt numbering runs in the browser.
Clear cart applies only to unposted work and requires confirmation. Completed
sales use separate returns, preserving all original rows.

ADMIN returns select one original line per operation, positive quantity, explicit
reason and condition. Restocking starts unchecked and requires an inspected
SELLABLE condition plus a separate original-batch restock choice. Damaged,
expired and other returns record a cash refund without inventory growth. A
read-only preview uses cumulative proportional HALF_UP cents from the original
rounded line; the server recomputes all caps and eligible batches under locks.
Cash refunds are records for physical cash handling, with no payment processor.

Observed summaries date sales by sale day and refunds by their own return day.
The daily product table contains actual POS_LIVE events. Missing days remain
unknown. There is no register-day close, completeness attestation, tax filing,
latent-demand correction or POS-to-ML merge. Historical imports and serving rules
remain unchanged.

This host's approved private environment settings persist FastAPI port
**18000**, frontend port **55173**, the matching proxy and local CORS origins.
Use the ordinary startup commands:

```bash
# From python/, with the existing virtual environment active:
python -m app

# Separate frontend/ terminal:
npm run dev

npm test -- --maxWorkers=1
npm run build
npm run lint
```

Changed-file ESLint and whole-repository lint results are reported separately in
[Phase 8](../docs/phase-8.md), along with actual tests and browser availability.
# Phase 9: current-store sales data quality

The ADMIN-only **Sales Data Quality** navigation opens five React JavaScript
views. Existing POS, Imports, Inventory, Products, ML, Forecasts, Reorder and
Getting Started behavior is preserved.

- `/app/data-quality`: five-step source evidence guide, real bounded summary
  counts and separate imported/POS/return-event reconciliation. Imported plus
  POS quantities are never presented as a reliable blended training target.
- `/app/data-quality/sources`: exact discovered-source mapping, explicit
  TEST/UNVERIFIED/VERIFIED_REAL classifications, required source/register scope,
  invoice namespace policy, versioned edits and immutable audit evidence.
- `/app/data-quality/days`: store-local range and date review, expected sources,
  verified register-close/export references, interruptions, explicit closure and
  historical product offering. No product is selected automatically: today's
  catalog does not prove a historical assortment. Missing evidence stays
  UNKNOWN/INCOMPLETE; closed days remain distinct from open zero-sales days.
- `/app/data-quality/overlaps`: bounded, paginated POSSIBLE_MATCH candidates,
  explicit audited persistence scans and reasoned line-pair decisions. Matching
  values and invoice strings do not establish cross-source duplicate identity.
- `/app/data-quality/training-preview`: explicitly selected source policies,
  bounded immutable observations, exclusions/lineage, coverage, separate return
  quantities, unknown/partial stock context, fingerprints and saved snapshots.
  `training_connected` must be false. Even ELIGIBLE_PREVIEW_ONLY is not a claim
  that the store is eligible for model training.

Review confirmation freezes the exact source fingerprint, optimistic version,
reason, evidence and UUID operation key. An uncertain acknowledgement retains
that same payload in memory for an explicit identical retry, including after
page navigation. Logout, role revocation, store change and a new login clear
these intents. Nothing is written to browser storage or broadcast. An old POST
replay is never treated as current readiness: the preview displays only after
a fresh GET validates its derived stale flag. A 409 requires refreshing and
explicitly reviewing again.

All private queries reuse the existing Axios/JWT client and session/store-scoped
React Query cache. Reviewed source-quality writes invalidate only source-quality
views. Existing POS/import/catalog/stock writes also invalidate this quality
cache because late source facts, changed identity or stock context may invalidate
earlier evidence. Immutable source audit pages load only when explicitly browsed;
pagination does not silently truncate a long event history. CASHIER routes are
denied before private quality queries, and FastAPI independently enforces access.

The UI never changes a receipt, source import, stock balance, model or forecast.
It never fills unknown dates with zero or estimates latent demand from stockouts.
Phase 6/7 history adapters are not connected to this preview. See the
[Phase 9 implementation and verification report](../docs/phase-9.md).

Reuse a healthy existing Vite listener. If it is stopped, the exact Git Bash
command remains:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
FASTAPI_PROXY_TARGET=http://127.0.0.1:18000 FRONTEND_PORT=55173 npm run dev
```

Stop only the development server started in that terminal with `Ctrl+C`. Do not
start another listener on the same port or stop an unrelated process.

```bash
npm test -- --maxWorkers=1
npm test -- --maxWorkers=1 src/features/data-quality/validation.test.js src/features/data-quality/DataQualityFlow.test.jsx
npm run build
npm run lint
```

Repository-wide lint has a pre-existing 15-error baseline in seven untouched
files. Report the actual command outcome; do not disable rules or call that
command successful. The Phase 9 report records full regression and changed-file
lint results after verification. Browser click-through or scanner/printer
hardware success must not be inferred from HTTP or component tests.

Verified Phase 9 frontend results: `npm test -- --maxWorkers=1` passed all
437 tests in 17 files (358 existing plus 79 new) in 152.38 seconds. The
production build passed with 2,912 transformed modules; lint passed for every
new or changed source/test file. Repository-wide lint still fails with exactly
the 15 pre-existing errors in seven untouched files. Earlier overlapping or
suspended runs produced timing failures in old Catalog/ML tests; their unchanged
isolated recheck passed all 71 cases, followed by the successful complete run.

## Phase 10: explicitly reviewed observed-sales evaluation

ADMIN opens **Reviewed ML dataset** beside the existing five Data Quality tabs,
or **Reviewed ML dataset workflow** from ML Experiments. Routes are
`/app/data-quality/reviewed-datasets` and
`/app/data-quality/reviewed-datasets/:datasetId`. Legacy `store_history` and
public `favorita` training choices retain their original meanings. The new
explicit origin is `reviewed_sales`; no latest dataset is selected automatically.

1. Review source identity, overlap and prior local-day evidence first.
2. Select a finite range, explicit source policies and up to twenty products.
   Each product captures exact current SKU/unit strings and a required reference
   proving historical identity/unit continuity. Current catalog membership alone
   is insufficient. Product search and selection are paginated.
3. Confirm a separate immutable assessment. Inspect every planned window, hash,
   actual observed/verified-zero count, retained/excluded fact and per-cell
   blocker. A truncated blocker summary explicitly links to paginated BLOCKED
   lineage; no observation or missing seam is silently omitted.
4. Approve only an eligible fresh manifest, with optimistic version, exact hash,
   human reason, evidence reference and separate source/unit acknowledgements.
   TEST/UNVERIFIED sources, unknown days, missing applicability, ambiguous
   overlaps and stale evidence cannot be overridden by a confirmation click.
5. Optionally confirm a separate CPU evaluation through the existing
   `/api/ml/training-runs` endpoint. The payload names `reviewed_dataset_id` and
   its exact approved manifest hash. A queue acknowledgement leads to existing
   persisted run review; it never claims training has completed.

The range is bounded to 366 literal local days, twenty sources/products and
50,000 raw facts, assembled through independently verified windows of at most
31 days and 5,000 facts. The proposed 140-prior-day form default does not prove
coverage. The existing 30-day baseline and 90-day XGBoost thresholds, lag-28
features and two-validation/one-test seven-day windows remain authoritative.
Planned origins are clearly distinguished from completed evaluation metrics.

Gross observed quantities remain exact decimal strings. Refund quantities stay
separate on their return-event day. UNKNOWN and CLOSED cells are not silently
zero-filled; verified zeros require complete OPEN-day historical product
evidence. Unknown/partial stock context does not recover latent customer demand.
Original transactions, inventory balances and Phase 9 disconnected previews are
unchanged. Those old previews retain `training_connected:false`.

Existing run and model pages display the new source badge and the exact approved
dataset/hash lineage. **REVIEWED_RELEASE_UNSUPPORTED** is explicit: Phase 10
enables evaluated training only for this origin. Deployment refit, activation
and operational forecasts are unavailable for it. It is not labelled as a public
benchmark. Existing legacy seven-day release paths remain separate; 14/30-day
support is not introduced.

Queries remain inside the existing session/store `data-quality` cache family,
so source/POS/import/catalog/stock changes invalidate reviewed readiness too.
New requests use a bounded 120-second timeout without changing global Axios
settings. Uncertain assessment, approval and training acknowledgements retain
their exact memory-only key/body. Each request checks the session again after
asynchronous Axios interceptors. Role/store/logout/new-session boundaries clear
intents and private caches; late acknowledgements cannot affect a later login.
Existing legacy and new reviewed training screens block a fresh origin while
the other has an unresolved queue acknowledgement.

Focused tests, followed by the complete serial regression, use:

```bash
npm test -- --maxWorkers=1 src/features/reviewed-datasets/validation.test.js src/features/reviewed-datasets/ReviewedDatasetFlow.test.jsx
npm test -- --maxWorkers=1
npm run build
npm run lint
```

No dependencies, private environment files, ports or Vite configuration changed.
The existing startup/shutdown commands above remain valid. Executed final
results, real HTTP/worker evidence and preservation checks are recorded in
[the Phase 10 implementation report](../docs/phase-10.md); component tests do
not constitute a browser click-through or proof of real retail model accuracy.

Phase 10 implementation verification on 10 November passed **499 tests in 19 files** in
125.99 seconds: all 437 prior cases plus 62 new cases, with no assertion or
timeout changes. Focused new tests passed 62 cases in 16.39 seconds; production
build passed 2,923 modules in 4.21 seconds, and changed-file ESLint passed with
zero errors/warnings. Full ESLint was executed and retains exactly the original
15 errors in seven untouched files. Preflight's full command had one existing
one-second Catalog lazy-load timing failure (436/437 passed); its unchanged
Catalog-file recheck passed all 28 cases before implementation. The final full
serial regression passed cleanly after database/CPU test contention ended.

The requested final verification on 11 November was **blocked**. These
historical results remain recorded separately from the later recovery.
On **16 November**, two unchanged complete serial runs passed **499/499**:
138.72 seconds before the full live flow and 144.04 seconds afterward, both
exit **0**. Build passed 2,923 modules in 2.02 seconds; all 21 changed JavaScript/
JSX files passed ESLint with zero errors/warnings. Global ESLint retains the
same 15 existing errors. Real API/worker/restart verification passed; rendered
browser interaction remains unperformed. Current evidence and signoff are in
[the updated Phase 10 report](../docs/phase-10.md).

The 10 November pass does not replace the failed 11 November complete command.
All four actual historical command results below
retain separate logs under ignored `data/processed/`, with exit/duration JSON
metadata beside each log:

- Complete `npm test -- --maxWorkers=1`: **494 passed / 5 failed**, 19 files
  (16 passed / 3 failed), 543.52 seconds (550.952 seconds shell), exit 1.
  Log: `phase10-final-frontend-tests-20261111.log`.
- Exact five-case recheck: **2 passed / 3 failed**, 113 intentionally
  unselected cases, 40.97 seconds (45.978 seconds shell), exit 1.
  Log: `phase10-final-frontend-five-case-recheck-20261111.log`.
- Three-case diagnostic with a restored process-only `DEBUG_PRINT_LIMIT=50000`:
  **0 passed / 3 failed**, 72 intentionally unselected cases, 35.79 seconds
  (44.479 seconds shell), exit 1.
  Log: `phase10-final-frontend-three-case-diagnostic-20261111.log`; an
  ANSI-stripped `phase10-final-frontend-three-case-diagnostic-plain-20261111.log`
  preserves the complete readable DOM output.
- Final five-case recheck after stopping only the temporary verification app
  services: **2 passed / 3 failed**, 113 intentionally unselected cases, 52.41
  seconds (58.448 seconds shell), exit 1.
  Log: `phase10-final-frontend-five-case-isolated-20261111.log`.

The complete command's failures were two existing Catalog `Milk 1 Liter`
lookups, an existing ML test's 5-second deadline, and two new reviewed-flow
`Training run #101` lookups. The final recheck retained the first Catalog
lookup and both new flow failures; its complete reviewed workflow exceeded the
unchanged 5-second deadline. Expanded diagnostics showed Catalog still loading
and the approved reviewed page retained during navigation, without an API/error
alert. The underlying cause of the missed deadlines is unproven; static review
did not demonstrate an application correctness defect. The conditional complete
rerun was not started after that 11 November recheck failed. No assertions,
deadlines, configuration or application source were changed during recovery;
later complete reruns and this documentation refresh are dated separately above.

Production build passed again with 2,923 modules in 2.22 seconds (exit 0;
`phase10-final-frontend-build-20261111.log`). Changed-file ESLint passed with
zero errors/warnings in 17.553 seconds (exit 0;
`phase10-final-frontend-changed-eslint-20261111.log`), while global ESLint again
reported the same 15 errors in seven untouched files in 31.598 seconds (exit 1;
`phase10-final-frontend-global-eslint-20261111.log`). The Node integration-service
tests passed all 8 cases with zero skips in 7,140.3782 ms (exit 0;
`phase10-final-node-tests-20261111.log`).

