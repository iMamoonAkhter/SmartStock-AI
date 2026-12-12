# Phase 3: catalog management and dashboard

Implemented in the existing SmartStock AI checkout. Phase 3 adds real
MySQL-backed category, product and supplier management to the authenticated
React JavaScript application. Phase 4 has not started.

Verification date: 2026-10-31 (Asia/Karachi).

## Delivered behavior

- ADMIN management routes: `/app/categories`, `/app/products`, `/app/suppliers`.
  Each provides listing, search, status filtering, sorting, server pagination,
  creation, editing, details and confirmed deactivation. Products also filter by
  category. Forms use React Hook Form and Zod; notifications use Sonner.
- API families: `/api/categories`, `/api/products`, `/api/suppliers`, each with
  GET list, POST create, and GET/PATCH/DELETE detail operations on `/{id}`.
  DELETE returns the preserved row with `is_active=false`.
- `GET /api/dashboard/summary` returns actual current-store active product,
  category and supplier counts. No sales, revenue, stock or forecast values are
  fabricated.
- CASHIER can read active products/categories through the API. All catalog
  writes, supplier access, dashboard summary and catalog management pages require
  ADMIN. Existing Users, Profile, System Status, login and logout remain available
  according to role. The backend checks authorization on every operation.
- Queries and counts use verified current-store membership. Foreign detail IDs
  return 404, foreign category assignments are rejected, and request bodies
  cannot select or change `store_id`.
- Category names, SKUs and non-null barcodes are unique per store, including
  inactive rows. SKU is trimmed/uppercased. Barcodes remain strings with leading
  zeros. Supplier duplicates mean the same normalized `(name, email, phone)`
  tuple in the current store; different contacts permit a repeated name.
- Money uses Decimal, MySQL DECIMAL(12,2), JSON decimal strings and exact PKR
  formatting. JSON floating-point inputs, negatives, excessive precision,
  nonfinite values and overflow are rejected. Minimum stock has three fractional
  digits and remains only a future reorder threshold.
- Products reference current-store categories. Active product creation, category
  changes and reactivation require an active category. Deactivating a category
  preserves its existing products. No stock or inventory records are created.

The [API contract](api/README.md) specifies all fields, limits, sorting options,
HTTP statuses, optional-field clearing and duplicate rules. The
[architecture document](architecture/README.md) describes service ownership.

## Database, dependencies and preservation

No database model or schema changes were necessary. No migration was created or
applied. The applied revision remains `20261030_01`; `alembic check` reports no
new upgrade operations. The existing applied migration was not edited.

No dependencies were installed or updated. Existing Python requirements, package
manifests, lockfiles, virtual environment and installed packages were reused.
Node.js, Compose configuration and all environment files remain unchanged.
FastAPI alone owns catalog data; Express still implements only its existing
integration-service foundation.

Pre-implementation data consisted of one existing store, user and membership,
with no catalog/inventory records. Verification uses generated records and
rollback fixtures or explicit ownership-checked cleanup. Existing identities,
password hashes, roles, settings, secrets and Docker volumes are preserved.
No dataset was read, moved or processed.

Final checks confirmed the original store/user/membership contents still match
their pre-change checksums, excluding ordinary login/update timestamps. Counts
remain one store, one user and one membership; all catalog/inventory tables are
empty after temporary verification cleanup. SHA-256 comparisons confirmed all
environment files, model definitions, the applied migration, requirements,
package manifests/lockfiles and Node files are unchanged. No original file was
deleted. A scan of 149 source/documentation/build/log files found no configured
database passwords or JWT signing secret outside the private environment files.

## Verification results

Preflight before implementation: 102 backend tests, 42 frontend tests and 8 Node
tests passed. MySQL SELECT 1, Redis PING, direct/proxied health checks and Alembic
current/check passed.

Final application checks:

- `cd python && python -m pytest -q`: **216 passed**, zero failures/skips.
  This includes all 102 previous tests and 114 new catalog cases. One existing
  Starlette/httpx deprecation warning remains.
- `cd frontend && npm test`: **92 passed in 6 files**, zero failures.
  This includes the previous 42 tests plus catalog validation/flow regressions.
- `cd nodejs && npm test`: **8 passed**, zero failures/skips.
- `cd frontend && npm run build`: **passed**, with no bundle-size warning.
- Ruff on changed/new Python application, tests and verification scripts:
  **passed**. Targeted ESLint on Phase 3 UI files: **passed**.
- `python -m alembic current`: **20261030_01 (head)**.
  `python -m alembic check`: **No new upgrade operations detected**.
- Compose syntax validation passed. MySQL and Redis were reused with their named
  persistent volumes. During the final continuation the containers and Node/Vite
  were stopped; their free ports were verified before restarting this project's
  services. No unrelated service was stopped.
- Final Compose status: MySQL **healthy**, loopback `23306:3306`; Redis
  **healthy**, loopback `6379:6379`. Both original named volumes retain their
  creation timestamp `2026-10-30T17:46:03Z`.
- Direct and Vite-proxied FastAPI, MySQL, Redis and Express health checks passed
  after restart. FastAPI reports version 0.3.0 with catalog routes loaded.

Backend coverage includes all category/supplier/product operations, duplicate
conflicts, invalid/nullable inputs, exact Decimal values, search wildcards,
pagination/sort bounds, same-store counts, foreign IDs, current roles, cashier
active-only reads, safe deactivation/history preservation, transaction rollback
and recovery after real MySQL constraint failures, and summary accuracy.

Frontend coverage includes product/category/supplier pages, forms, category
options across pages and inactive-category filters, validation, decimal/barcode
transport, search, pagination, loading/errors, successful writes, confirmation,
role-aware navigation, summary invalidation, modal keyboard behavior, fresh edit
details, and logout/session-change cancellation. A cached detail response cannot
initialize an edit form before its fresh request completes; later refetches do
not overwrite typing. Initial empty search no longer resets a quick page change.

## Live end-to-end check

Run with the development services available, from Git Bash:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python scripts/verify_auth_flow.py
python scripts/verify_catalog_flow.py
```

The real HTTP checks through Vite passed:

1. Log in as a temporary ADMIN and verify JWT/current-store identity.
2. Create Dairy, Milk 1 Liter and a supplier in two temporary stores, reusing the
   same SKU/barcode across stores; verify each sees only its own catalog/counts.
3. Edit the category, supplier and selling price to `285.50`; check committed
   MySQL Decimal persistence and a leading-zero barcode.
4. Search and paginate, and reject foreign record reads/updates/deactivation and
   foreign category assignments.
5. Create/log in a CASHIER; permit active catalog reads and reject catalog writes,
   supplier access and summary access.
6. Deactivate records, confirm rows/references remain, dashboard counts change
   only in the affected store, and no inventory transaction exists.
7. Verify existing authentication, user creation, duplicate handling and a current
   role change affecting an already-issued token.
8. Remove only generated records belonging to that invocation. No credentials or
   bearer tokens are printed.

For an interactive check, sign in using your existing ADMIN at
<http://localhost:5173/login>. Visit Products, Categories and Suppliers, create a
category before an active product, inspect/edit records, search/filter/page, and
check dashboard counts. Deactivation is confirmed and reversible through Edit.
Check Users, Profile and System Status. Sign in as CASHIER and confirm management
links are absent and direct management URLs show Access denied.

## Running and stopping

The complete Git Bash setup/start/test/stop commands remain in the
[root README](../README.md). No environment regeneration is needed for Phase 3.
Use MySQL host port **23306**, Redis 6379, FastAPI 8000, Express 3001 and React
5173. Reuse running services instead of starting duplicate servers.

```bash
# Root terminal: reuse healthy containers, or start them after checking free ports.
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps

# Separate FastAPI terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app

# Separate Express terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev

# Separate React terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev

# Stop each foreground app with Ctrl+C, then stop this project's containers.
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose down
```

Named volumes survive `down`. Never add the volume-removal flag. Docker Desktop's
CLI may require reopening Git Bash/VS Code to refresh PATH on this Windows host.

## Limitations and next phase

- Browser automation was unavailable in this session. No claim is made that a
  browser click-through or visual screenshot review passed. React component tests,
  production build, and real HTTP verification through Vite were executed.
- Vitest could not start fork workers in the restricted sandbox; its successful
  92-test run and build executed outside that sandbox. Earlier live-check failures
  while infrastructure was stopped were resolved by restarting the local services.
- Whole-project ESLint still has existing Phase 1/2 diagnostics (health error
  handling, auth validation regex, mixed exports in ProtectedRoute and LoginPage
  ref rules). Phase 3 targeted lint passes; those unrelated diagnostics were not
  silently refactored.
- Access tokens remain memory-only and reload requires login. Server token
  revocation/refresh and production deployment hardening remain outside this work.
- Supplier duplicate enforcement serializes supplier writes per store; direct SQL
  writers must not bypass the authoritative FastAPI catalog service.
- Inventory receiving, stock movement processing, POS, CSV workflows, forecasting,
  jobs and external integrations remain unimplemented. Products explicitly show
  **Stock not tracked yet**.

Recommended Phase 4: store-scoped inventory receiving with auditable batch/stock
movements, atomic quantity calculation, permissions and concurrency/isolation
tests. Do not add an independently editable current-stock field. Phase 4 was not
started.

## Complete Phase 3 file inventory

### Created

- `python/app/api/routes/catalog.py`: catalog and dashboard routers.
- `python/app/schemas/catalog.py`: validated requests/responses and exact decimals.
- `python/app/services/catalog.py`: scoped queries, transactions, validation and writes.
- `python/tests/test_catalog.py`: 114 real MySQL catalog/authorization regression cases.
- `python/scripts/verify_catalog_flow.py`: ownership-checked live verification/cleanup.
- `frontend/src/api/catalog.js`: catalog requests on the existing API client.
- `frontend/src/components/Modal.jsx`: accessible reusable modal.
- `frontend/src/features/catalog/CatalogDialog.jsx`: fresh details/edit/deactivation dialogs.
- `frontend/src/features/catalog/CatalogForm.jsx`: shared validated catalog forms.
- `frontend/src/features/catalog/CatalogFlow.test.jsx`: catalog and session UI regressions.
- `frontend/src/features/catalog/format.js`: exact PKR and timestamp presentation.
- `frontend/src/features/catalog/useCatalogWrite.js`: session-aware writes and invalidation.
- `frontend/src/features/catalog/validation.js`: catalog form schemas and normalization.
- `frontend/src/features/catalog/validation.test.js`: form/decimal/format cases.
- `frontend/src/pages/CatalogPage.jsx`: reusable catalog management page.
- `docs/phase-3.md`: this implementation report and complete file inventory.

### Modified

- `python/app/main.py`: catalog routing, safe errors, CORS methods and version.
- `python/scripts/verify_auth_flow.py`: reusable explicit HTTP method and creation guard.
- `frontend/src/App.jsx`: shared notification toaster.
- `frontend/src/index.css`: reusable catalog form/table/action styles.
- `frontend/src/features/auth/AuthFlow.test.jsx`: preserve auth behavior with new UI.
- `frontend/src/features/auth/ProtectedRoute.jsx`: unmount identity queries on logout.
- `frontend/src/features/auth/SessionBoundary.jsx`: dismiss old-session notifications.
- `frontend/src/layouts/AuthenticatedLayout.jsx`: ADMIN catalog navigation.
- `frontend/src/pages/DashboardPage.jsx`: actual active catalog counts and links.
- `frontend/src/routes/AppRoutes.jsx`: protected ADMIN catalog routes.
- `frontend/vite.config.js`: vendor chunk organization for the production build.
- `frontend/README.md`: routes, catalog forms, session behavior and checks.
- `README.md`: catalog usage/rules, verification and updated phase scope.
- `docs/api/README.md`: full catalog and summary HTTP contracts.
- `docs/architecture/README.md`: catalog data flow and ownership.

No existing source file was deleted. Ignored build/cache/runtime log artifacts
are excluded from this inventory. Environment files, model definitions, applied
migration, manifests/lockfiles, datasets and Node source were not modified.
