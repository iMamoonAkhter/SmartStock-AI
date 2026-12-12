# SmartStock HTTP contract: Phases 1 to 10

FastAPI owns authentication and business data. Its API base is
`http://localhost:8000/api`; Swagger is available at
<http://localhost:8000/docs>. React uses relative `/api` requests through Vite.
On the current Windows host, reserved port ranges require FastAPI **18000**
and React **55173**, now persisted in the owner-approved local `.env` files,
including the matching API proxy and local CORS origins. Explicit runtime
overrides still work. Swagger is <http://localhost:18000/docs>; portable source
defaults remain unchanged.

## Health endpoints preserved from Phase 1

`GET http://localhost:8000/api/health` returns HTTP 200:

```json
{"service":"smartstock-fastapi","status":"ok"}
```

`GET http://localhost:8000/api/health/database` executes MySQL `SELECT 1`.
Success is HTTP 200 with `service: "smartstock-mysql"` and `status: "ok"`.
Unavailable is HTTP 503 with `status: "unavailable"` and a safe message.

`GET http://localhost:8000/api/health/redis` executes Redis `PING`. Success is
HTTP 200 with `service: "smartstock-redis"` and `status: "ok"`. Unavailable is
HTTP 503 with `status: "unavailable"` and a safe message.

`GET http://localhost:3001/health` returns HTTP 200:

```json
{"service":"smartstock-nodejs","status":"ok"}
```

Vite forwards `/api/*` unchanged to FastAPI and strips `/integrations` before
forwarding to Express: `GET /integrations/health` becomes `GET /health`.

Each backend assigns request IDs and emits safe structured logs. Responses
must never contain credentials or connection strings. Dependency failures
do not change the liveness route's result. These health endpoints remain public
and independent of login. React retains the connectivity screen at
`/connectivity` and exposes it within the authenticated layout at `/app/status`.

## Authentication

Send protected requests with `Authorization: Bearer <access_token>`. The
Swagger **Authorize** control accepts the bearer access token. Never place
tokens in URLs or logs.

`POST /api/auth/login` accepts a JSON object containing exactly:

- `email`: a valid email address, trimmed and normalized to lowercase.
- `password`: the entered password, preserved without trimming; 1–128 characters.
- `store_code`: trimmed and converted to uppercase; 1–64 letters, numbers,
  hyphens or underscores, beginning with a letter or number.

A successful login returns HTTP 200 with these fields:

- `access_token`: signed JWT string.
- `token_type`: `"bearer"`.
- `expires_in`: lifetime in seconds; 1800 by default.
- `expires_at`: expiration as an ISO 8601 UTC timestamp.
- `user`: safe user object with `id`, `full_name`, `email` and `is_active`.
- `store`: safe store object with `id`, `code`, `name`, `address`, `phone`,
  `timezone` and `is_active`. `address` and `phone` can be null.
- `role`: `"ADMIN"` or `"CASHIER"` for the current store membership.

Login verifies the Argon2 password hash and active user, store and membership
against MySQL, then records `last_login_at` in UTC. Unknown users, incorrect
passwords, unknown stores, missing memberships and disabled accounts all return
HTTP 401 with `{"detail":"Invalid authentication credentials."}`. Malformed
input returns HTTP 422. Missing or insufficient JWT configuration and database
failures return a sanitized HTTP 503; the liveness endpoint remains usable.

`GET /api/auth/me` requires authentication and returns HTTP 200 with the same
`user`, `store` and `role` fields. It does not issue another token. Invalid,
expired or incorrectly signed tokens, and newly disabled users, memberships
or stores return HTTP 401 with the generic authentication message.

`GET /api/stores/current` requires authentication and returns HTTP 200 with
the safe store object directly. Store scope comes from the verified access
token and current membership; the endpoint does not accept a store ID for
selecting another store.

JWTs use a fixed HS256 algorithm and validate signature, issuer, audience,
expiration and required identity claims. Claims identify the user (`sub`),
current store (`store_id`), issue time (`iat`) and expiration (`exp`). Roles
come from the current MySQL membership on every protected request; a role
claim cannot grant permission. `JWT_ACCESS_TOKEN_MINUTES` configures the
lifetime from 1–120 minutes, with a 30-minute default.

The React application keeps access tokens in Zustand application memory.
Reloading requires login again. Logout clears the client session; it does
not revoke an already-issued JWT on the server. Protected-request HTTP 401
responses clear the matching client session. HTTP 403 shows an access-denied
state and does not automatically log out the user. Authenticated routes are
`/app`, `/app/profile`, `/app/status` and the admin-only `/app/users`.

## Store user administration

`GET /api/admin/users` requires an active `ADMIN` membership. It returns HTTP
200 with `items`, `total`, `limit` and `offset`. Optional query parameters are
`limit` (default 50, minimum 1, maximum 100) and `offset` (default 0, minimum 0).
Results are ordered by user ID and include only memberships in the current
store, including inactive users or memberships.

Each item contains exactly `id`, `full_name`, `email`, `is_active`, `role`,
`membership_is_active`, `created_at` and `last_login_at`. User timestamps are
ISO 8601 UTC values; `last_login_at` can be null. Passwords and password hashes
are excluded.

`POST /api/admin/users` requires `ADMIN` and accepts a JSON object containing
exactly `full_name`, `email` and `password`. The name is trimmed and must
contain 1–150 printable characters. Email follows the same normalization as
login. New passwords must contain 12–128 characters, including uppercase and
lowercase letters, a number and a symbol.

The endpoint transaction creates one user and one active `CASHIER` membership
in the administrator's current store. HTTP 201 returns the created item in
the same shape as a user-list item. It accepts neither a role nor a store ID;
extra fields return HTTP 422. An existing normalized email anywhere in the
database returns HTTP 409 with
`{"detail":"An account could not be created with these details."}`. It does
not attach that existing account, reset its password, or change its role.
Concurrent duplicate creation is rolled back and returns the same conflict.

`CASHIER` can log in, view their own profile/current store, and access the
application foundation. Both admin endpoints reject a cashier with HTTP 403
and `{"detail":"You do not have permission to perform this action."}`.
Store scope never comes from a client-provided store ID: service-layer
authorization derives it from verified active membership.

## Errors and scope

Protected endpoints return HTTP 401 for missing or invalid bearer credentials
and include `WWW-Authenticate: Bearer`. HTTP 403 means the authenticated
membership lacks the required role. Validation failures return HTTP 422 with
`detail` entries containing only `loc`, `msg` and `type`; submitted passwords
and raw input values are excluded. Database and auth-configuration failures
return HTTP 503 with a safe `detail`, `request_id` and `Retry-After: 5` header.
Unexpected failures return a sanitized HTTP 500. FastAPI responses include
`X-Request-ID` for troubleshooting without disclosing internal exceptions.

There is no public registration endpoint, administrator-promotion endpoint,
refresh-token endpoint or logout/revocation API. The local interactive admin
initialization utility is described in the [project README](../../README.md).
Later sections define catalog, inventory, imports, forecasting and Phase 8
cash POS. External integration writes remain outside the implemented scope.
Express retains only its Phase 1 health contract and does not duplicate
authentication or catalog logic.

## Phase 3 catalog endpoints

Every catalog endpoint requires a valid bearer token and a currently active
user, store and membership. The server derives `store_id` from that verified
membership. Request bodies cannot select or change a store; unexpected fields,
including `store_id`, return HTTP 422. Both list results and their total counts
use the same current-store restrictions.

Categories:

- `GET /api/categories`: paginated category list.
- `GET /api/categories/{category_id}`: one current-store category.
- `POST /api/categories`: create a category; HTTP 201.
- `PATCH /api/categories/{category_id}`: update supplied fields; HTTP 200.
- `DELETE /api/categories/{category_id}`: set `is_active` to false; HTTP 200.

Products:

- `GET /api/products`: paginated product list.
- `GET /api/products/{product_id}`: one current-store product.
- `POST /api/products`: create a product; HTTP 201.
- `PATCH /api/products/{product_id}`: update supplied fields; HTTP 200.
- `DELETE /api/products/{product_id}`: set `is_active` to false; HTTP 200.

Suppliers:

- `GET /api/suppliers`: paginated supplier list.
- `GET /api/suppliers/{supplier_id}`: one current-store supplier.
- `POST /api/suppliers`: create a supplier; HTTP 201.
- `PATCH /api/suppliers/{supplier_id}`: update supplied fields; HTTP 200.
- `DELETE /api/suppliers/{supplier_id}`: set `is_active` to false; HTTP 200.

`GET /api/dashboard/summary` returns HTTP 200 with actual current-store counts:

```json
{"active_products":0,"active_categories":0,"active_suppliers":0}
```

The example shows an empty store; these values are queried from MySQL. The
summary contains no sales, stock, revenue or forecasting estimates.

ADMIN can read active and inactive current-store catalog records and perform
all catalog writes. Supplier reads and the dashboard summary are also ADMIN
only. CASHIER can read active products and categories. For cashier lists, the
server always enforces `is_active=true`, even when the caller requests false.
An inactive or foreign-store detail is HTTP 404. Cashier writes, supplier
access and summary access return HTTP 403. These rules are enforced in routes
and services, independently of the frontend's hidden management links.

### List queries and response

All three list endpoints accept:

- `page`: integer, default 1, minimum 1, maximum 1,000,000.
- `page_size`: integer, default 20, minimum 1, maximum 100.
- `search`: text, trimmed, maximum 200 characters after trimming; default empty.
- `is_active`: optional boolean; omit it to include both states for ADMIN.
- `sort_by`: an allowlisted field; default `name`.
- `sort_order`: `asc` or `desc`; default `asc`.

Products additionally accept a positive integer `category_id`. A foreign
category filter cannot reveal another store's products and returns an empty
current-store result. Product search matches name, SKU or barcode. Supplier
search matches name, email or phone. Category search matches name. Search uses
MySQL's existing case/accent-insensitive collation; `%`, `_` and escape
characters are treated as literal search text, not SQL wildcards.

Allowed category sort fields are `name`, `created_at`, `updated_at` and
`is_active`. Supplier fields are the same plus `email`. Product fields are
`name`, `sku`, `barcode`, `category_name`, `purchase_price`, `selling_price`,
`minimum_stock`, `unit`, `is_active`, `created_at` and `updated_at`. Unsupported
fields/directions return HTTP 422. A secondary ascending ID order makes ties
stable. Sort input is never interpolated into raw SQL.

Every list returns this shape:

```json
{"items":[],"page":1,"page_size":20,"total":0,"total_pages":0}
```

An empty result has zero total pages. A valid page beyond the available records
has an empty `items` list while retaining the current-store total.

### Category and supplier fields

Category creation requires `name` (trimmed, 1 to 150 printable characters).
Optional `description` accepts up to 2,000 characters, including line breaks;
null or whitespace-only input clears it. `is_active` is a strict JSON boolean
and defaults to true. Category names are unique within each store under the
existing MySQL collation, including inactive records. Another store can use
the same category name.

Supplier creation requires `name` with the same length rules. Optional fields
are `phone`, `email` and `address`; null or blank input clears them. Addresses
accept up to 2,000 characters including line breaks. Email must be valid when
provided and is stored in lowercase. Phone input accepts Pakistan and
international numbers with 7 to 20 digits, an optional leading `+`, and spaces,
parentheses or hyphens, with a maximum input length of 32 characters. Formatting
separators are removed before storage, preserving the leading `+` and zeros.
`is_active` defaults to true and requires a JSON boolean.

The supplier duplicate policy rejects the same normalized `(name, email,
phone)` tuple within one store, including inactive suppliers. Name comparison
uses the existing MySQL case/accent-insensitive collation. Both absent contacts
count as the same tuple. The same name with a different email or phone is
allowed, and different stores can reuse any tuple. Supplier writes serialize
on the current store row and perform a locking duplicate lookup so concurrent
requests cannot bypass this policy under MySQL REPEATABLE READ. No supplier
unique-name constraint or migration was added.

Category responses contain `id`, `store_id`, `name`, `description`, `is_active`,
`created_at` and `updated_at`. Supplier responses contain `id`, `store_id`,
`name`, `phone`, `email`, `address`, `is_active`, `created_at` and `updated_at`.
Timestamps represent persisted UTC values using ISO 8601 with an explicit
`+00:00` offset. Existing MySQL columns store second resolution.

### Product fields and exact decimal values

Product creation requires `name`, `sku`, `category_id`, `purchase_price` and
`selling_price`. The product name is trimmed and contains 1 to 200 printable
characters. SKU is trimmed, uppercased and contains 1 to 100 characters. SKU
must be unique within its store, including inactive products.

`barcode` is an optional string of up to 100 printable characters. Null or blank
input means no barcode. Numeric JSON values are rejected; numeric text preserves
leading zeros. Non-null barcodes must be unique within a store, including
inactive products. Another store may use the same SKU or barcode.

`category_id` must be a positive JSON integer naming a category in the current
store. A missing or foreign category returns HTTP 404. New active products,
active products moved to another category, and product reactivation require an
active category, otherwise HTTP 422 is returned. Inactive products may refer to
an inactive current-store category. Category deactivation preserves existing
products and their relationship, and unrelated edits to those products remain
allowed. It does not implicitly deactivate products.

`description` follows the category description rules. `unit` contains 1 to 32
trimmed printable characters and defaults to `unit`. `is_active` is a strict
boolean and defaults to true. Optional `minimum_stock` defaults to `0.000`.

Send prices and minimum stock as decimal strings, or as JSON integers for whole
values. JSON floating-point numbers and booleans are rejected. Values must be
non-negative, finite and written without exponent notation. Money supports at
most two fractional digits and a maximum of `9999999999.99`; minimum stock
supports three fractional digits and a maximum of `99999999999.999`. Excess
precision and overflow return HTTP 422. The backend uses Decimal throughout
and does not perform floating-point financial arithmetic.

Product responses contain `id`, `store_id`, `name`, `sku`, `barcode`,
`category_id`, `category_name`, `description`, `purchase_price`, `selling_price`,
`minimum_stock`, `unit`, `is_active`, `created_at` and `updated_at`. Prices are
always JSON strings with exactly two fractional digits; minimum stock is a
string with exactly three. The frontend displays actual prices in PKR.

For example, a valid request body is:

```json
{
  "name":"Milk 1 Liter",
  "sku":"MILK-001",
  "barcode":"00896400000001",
  "category_id":1,
  "purchase_price":"250.00",
  "selling_price":"280.00",
  "minimum_stock":"10.000",
  "unit":"pcs"
}
```

The category ID in the example must be replaced with a current-store category.
There is no editable `current_stock` field, inventory receiving, opening-stock
transaction or stock mutation in Phase 3. The UI labels stock as not tracked yet.

### Updates, deactivation and errors

PATCH validates the same rules as creation and applies only supplied fields.
Empty objects, unknown fields, null required fields and malformed values
return HTTP 422. Optional description, barcode and supplier contact/address
fields can explicitly be cleared with null. Required fields such as name, SKU,
category, prices, minimum stock, unit and status cannot be set to null.

DELETE is safe deactivation and returns the updated object, preserving its ID
and references. Repeating it leaves the record inactive. ADMIN may reactivate
records with PATCH, subject to the same relationship/uniqueness checks. No
DELETE endpoint physically removes a category, supplier or product.

Missing and foreign-store records share HTTP 404 responses. Duplicate category
names, SKUs, barcodes and supplier tuples return HTTP 409 with a safe message.
The database constraints remain authoritative for racing category/product
writes; failed SQL transactions are rolled back. Other database failures use
the existing sanitized HTTP 503 boundary. Validation details never include
submitted raw values, SQL statements, credentials or stack traces. Relationship
and unsupported-sort HTTP 422 responses use a safe string `detail`.

The Phase 3 React management routes are `/app/categories`, `/app/products` and
`/app/suppliers`, all ADMIN only. Existing dashboard, users, profile, login,
logout and system-connectivity routes remain available according to role.
Phase 3 reuses the original eight-table schema and Alembic revision
`20261030_01`; it adds no database migration or inventory processing.

## Phase 4: physical inventory and immutable audit documents

All routes below use the existing bearer token and verified current store.
ADMIN can use every inventory route. CASHIER can only read `/stock`,
`/products/{product_id}/stock` and `/products/{product_id}/batches`, restricted
to active products; batch supplier fields are null for Cashiers. Receiving,
adjustments, global batches, receipts, movements, alerts, reconciliation and
inventory summary require ADMIN. Foreign detail IDs return 404. Request bodies
forbid unknown fields, including arbitrary `store_id`.

Available operations:

- `POST /api/inventory/receipts`: receive one atomic delivery; HTTP 201.
- `GET /api/inventory/receipts` and `GET /api/inventory/receipts/{id}`:
  historical delivery documents with their line items and movement IDs.
- `GET /api/inventory/stock`: grouped product inventory availability.
- `GET /api/inventory/products/{product_id}/stock`: a single product's stock.
- `GET /api/inventory/products/{product_id}/batches`: product physical batches.
- `GET /api/inventory/batches`: current-store batch management.
- `GET /api/inventory/movements`: immutable ledger history.
- `POST /api/inventory/adjustments`: confirmed count correction, damage or
  expired disposal; HTTP 201.
- `GET /api/inventory/adjustments/{id}`: adjustment and its movement rows.
- `GET /api/inventory/alerts`: low-stock, zero-stock and expiry alerts.
- `GET /api/inventory/summary`: actual physical/sellable quantities and counts.
- `GET /api/inventory/reconciliation`: read-only batch/ledger discrepancies.

Inventory GET responses send `Cache-Control: no-store`. List responses use
`{items,page,page_size,total,total_pages}`. Page defaults to 1 (maximum
1,000,000), page size defaults to 20 (maximum 100), and `search` is trimmed,
limited to 200 characters and treated literally, including `%` and `_`.
Sorting uses allowlisted fields with a stable ID tie-breaker. All quantities
are three-decimal JSON strings, all monetary values are two-decimal strings,
and timestamps are UTC ISO strings. Expiry dates must be valid `YYYY-MM-DD`
strings or null, never timestamps/numeric values. No inventory endpoint edits
a product's prices or original batch received quantity.

### Receive stock and retry safely

```json
{
  "supplier_id": 1,
  "supplier_invoice_number": "INV-2026-001",
  "idempotency_key": "your-random-unique-receipt-key",
  "items": [
    {
      "product_id": 1,
      "quantity_received": "100.000",
      "purchase_cost": "255.00",
      "batch_number": "MILK-B-101",
      "expiry_date": "2026-11-20"
    }
  ]
}
```

Replace example IDs with active products and an active supplier from the
current store. One receipt contains 1-100 lines. Quantities must be positive,
with at most three decimals and maximum `99999999999.999`; purchase cost is
nonnegative, with at most two decimals and maximum `9999999999.99`. Use decimal
strings or integers; floating-point JSON numbers, bools, exponent notation,
overflow and excess precision are rejected with 422. Invoice numbers are
optional up to 128 characters; batch numbers are optional up to 100.

Each line creates its own physical batch, even when another receipt uses the
same human batch label. Batch IDs are authoritative and incompatible batches
are never silently merged. Omitted labels become `REC-{receipt_id}-{line}`.
Repeated products within one delivery require different labels or expiry
dates; exact duplicate product/label/expiry lines return 422. Past expiry dates
are retained as expired physical stock, never included in sellable quantities.

The response contains `id`, `store_id`, supplier ID/name/invoice,
`idempotency_key`, `received_at`, `created_at`, creator ID/name, `total_cost`
and `items`. Each item has `id`, product ID/name/SKU, batch ID/label/expiry,
`quantity_received`, `purchase_cost`, `line_total`, and `movement_id`.
Line totals round Decimal quantity times unit cost to two places using
ROUND_HALF_UP; receipt total sums those rounded line totals. Historic names,
SKUs and purchase costs are snapshots and remain stable after catalog edits.

Idempotency keys are 8-128 ASCII letters/digits or `_.:-`, starting with a
letter/digit. Keys are case-sensitive and unique per store and operation
family. Reusing a key with the same canonical request returns the original
successful HTTP 201 document with no additional stock or movements. Decimal
representation and receipt-line reordering do not change canonical identity;
replay preserves the original stored line order. Reusing a key with different
content returns 409. Do not generate a new key merely to retry a failed network
response. MySQL unique constraints and current locking reads provide duplicate
protection for concurrent requests, independent of frontend button state.

All receipt documents, lines, physical batches and positive `RECEIPT`
movements commit in one transaction. Validation, constraint or database
failure rolls the complete transaction back. Existing product purchase prices
are not overwritten. Movement references are `reference_type=STOCK_RECEIPT`
and `reference_id` equal to the receipt ID as a string.

### Stock definitions, batch listings and alerts

`GET /stock` supports `product_id`, comma-separated `product_ids` (up to 100),
`category_id`, `is_active`, `status`, pagination, literal product name/SKU/barcode
search and `sort_order=asc|desc`. Admin's omitted `is_active` includes both
states; Cashier is always active-only. Sorting fields are `product_name`,
`sku`, `category_name`, `on_hand_stock`, `sellable_stock`, `expired_stock`,
`minimum_stock` and `status`; default is product name ascending.

Each stock row has product ID/name/SKU, category ID/name, unit, active state,
minimum stock, `on_hand_stock`, `expired_stock`, `sellable_stock`, `batch_count`,
`inventory_initialized`, `status`, `is_low_stock` and `is_out_of_stock`.
On-hand is all remaining physical stock. Expired means expiry before the
store's current local date; today remains sellable. Sellable is on-hand minus
expired. Null expiry stays sellable. Store timezone defaults/falls back to
Asia/Karachi. Grouped SQL aggregates prevent per-product inventory queries.

Zero-batch products return zero quantities and `NOT_INITIALIZED`, without
fabricating opening inventory. Other statuses are `OUT_OF_STOCK` at zero
sellable, `LOW_STOCK` at sellable <= minimum, then `IN_STOCK`. The low-stock
boolean includes zero stock as the threshold definition requires. Active
uninitialized products therefore appear in both low/out-of-stock alerts.

Global batches support `product_id`, `supplier_id`, `has_remaining`,
`expiry_status`, search, pagination and sorting by `created_at` (default
descending), `expiry_date`, `product_name`, `remaining_quantity`, `batch_number`.
Product batches support the same parameters except supplier/product IDs.
Rows contain ID/store/product ID/name/SKU, supplier ID/name, batch label,
original received quantity, current remaining quantity, expiry, days remaining,
expiry status and UTC creation time. Supplier fields are null for Cashier.
Expiry status uses exclusive nearest buckets: `EXPIRED`, `EXPIRING_3_DAYS`
(0-3), `EXPIRING_7_DAYS` (4-7), `EXPIRING_30_DAYS` (8-30), `FRESH` (>30),
or `NO_EXPIRY`. Depleted rows remain available unless `has_remaining=true`.

`GET /alerts?kind=` accepts `low_stock`, `out_of_stock`, `expired`,
`expiring_3`, `expiring_7`, `expiring_30`, `no_expiry`. The first two return
active-product stock rows. Others return batch rows with remaining quantity
greater than zero. Expiring alert windows include today through N days;
unlike nearest status buckets, these windows overlap intentionally.
Expiry never automatically deducts or deletes physical stock.

### Adjustments, damage, disposal and compensation

```json
{
  "idempotency_key": "your-random-unique-adjustment-key",
  "product_id": 1,
  "movement_type": "DAMAGE",
  "quantity_change": "-5.000",
  "batch_id": 1,
  "reason": "Five cartons damaged during handling",
  "reference_note": "Physical recount"
}
```

`movement_type` is `ADJUSTMENT_IN`, `ADJUSTMENT_OUT`, `DAMAGE`, or
`EXPIRY_DISPOSAL`. A nonzero signed three-decimal quantity and 3-1000 character
reason are required; a reference note is optional up to 500 characters.
ADJUSTMENT_IN requires a positive quantity; every other type requires negative.
Adjustment keys follow the same persistent idempotency rules as receiving.

Positive adjustments require an active product and create a separate batch
with no supplier/purchase receipt/cost. Do not provide `batch_id`; optional
`batch_number` and `expiry_date` define the adjustment batch, whose generated
label defaults to `ADJ-{adjustment_id}`. Its original received/remaining
quantity is the count found. Existing received quantities are never inflated.

Negative adjustments permit an optional same-product/current-store `batch_id`.
Without it, manual count corrections/damage allocate physical remaining stock
by expiry ascending, null expiry last, then batch ID. This may include expired
stock because physical stock is being corrected. EXPIRY_DISPOSAL allocates
only batches whose expiry is before the store-local date. Insufficient eligible
stock returns 409; affected batches are locked and cannot become negative.
Inactive products can have physical stock deducted/disposed but cannot receive
positive adjustments. Deduction batch labels/expiry derive from existing
batches and cannot be replaced through the request.

The response includes the immutable adjustment document, creator, exact signed
quantity and every resulting movement. Each batch allocation appends its own
signed movement using `reference_type=STOCK_ADJUSTMENT` and string adjustment
ID. No normal API updates/deletes audit rows. For correction of a mistake,
provide `correction_of_movement_id` and the exact inverse quantity. The original
must belong to the same product/store and can be compensated only once.
A negative compensation selects the original batch. Positive compensation
creates a new batch preserving the original batch expiry; a supplied different
expiry is rejected. The original ledger row remains unchanged.
POS SALE/RETURN movements cannot be compensated through this adjustment field;
use the audited POS return workflow, which enforces original sale entitlements.

### Audit, summary and reconciliation

Movements support product, batch, movement type, creator ID, date-from/date-to,
literal search, pagination, and sorting by `created_at` (default descending),
`quantity_change`, `product_name`, `movement_type`. Types are RECEIPT, the
four adjustment types, SALE and RETURN. Date filters are inclusive
store-local calendar dates converted to UTC boundaries. Rows contain ID/store,
product ID/name/SKU, batch ID/label, type, signed quantity, business reference,
responsible user ID/name, timestamp, and adjustment reason/reference note.
The nullable `pos_sale_allocation_id` and `pos_return_allocation_id` identify
POS allocation lineage; they remain null for other movement types.
Receipt listings support supplier ID, date range, invoice/supplier search and
sorting by `received_at` (default descending), `created_at`, invoice number.

Summary fields are `on_hand_units`, `sellable_units`, `expired_units`,
`low_stock_products`, `out_of_stock_products`, `expiring_batches`,
`expired_batches`, `recently_received_units`, `store_date`, `timezone`.
Physical quantities/batch counts retain inactive-product inventory. Low/out
counts consider active products. Expiring means non-depleted batches from
today through 30 days; recently received means receipt quantities in the last
seven UTC 24-hour periods. Counts are queried on demand, never persisted as
stale alert records.

Reconciliation compares every batch's remaining quantity with its summed
signed movement balance. It returns `consistent`, `checked_batches`,
`discrepancy_count`, `unbatched_movement_count` and a paginated `items` list.
Items have `batch_id`, product ID/name, `remaining_quantity`,
`movement_balance`, `difference` (remaining minus ledger), and `consistent`.
The default `discrepancies_only=true` lists only differences; false also lists
balanced batches. Legacy movements without a batch are flagged separately.
The check never overwrites discrepancies or invents opening movements.

`plan_batch_allocation` in the Python inventory service is a reusable,
read-only FEFO planner. By default it excludes expired batches, orders expiry
ascending/null last/ID, validates ownership and raises on insufficient stock.
Future callers applying its plan must use the same transaction and row locks;
Phase 4 does not implement checkout or sales.

Inventory writes take a store lock, current idempotency locking reads, sorted
product locks and affected batch locks. This deliberately serializes writes
within a store in Phase 4 while allowing independent stores to proceed. Read
aggregates remain ordinary SQL reads. Relationship/state validation errors
return safe 404/422; key conflicts/insufficient quantities return 409; SQL
failures use the existing sanitized 503 response with complete rollback.

Additive Alembic revision `20261031_01` creates `stock_receipts`,
`stock_receipt_items`, and `stock_adjustments`. The original eight tables and
revision `20261030_01` are unchanged. New composite foreign keys enforce store
ownership, DECIMAL columns/checks enforce quantity/cost bounds, and MySQL
case-sensitive unique keys enforce idempotency. Startup never creates tables.
# Phase 5: durable imports and analytical history

All following operations require an active current-store **ADMIN** membership.
Cashier requests return 403, missing authentication 401, and foreign import or
product identifiers 404. Responses use `Cache-Control: no-store`. No caller may
set store ownership. Inventory and its audit ledger are never changed by imports.

## Endpoints

- `POST /api/imports/upload`: multipart `file`, `import_type` (`products`,
  `suppliers`, `sales`), optional `source_system` (default `store_export`). Returns
  201 with a durable import detail and validated preview; no catalog/sales writes.
- `GET /api/imports/limits`: current byte/row limits, supported formats/date
  formats and each type's canonical required/optional fields.
- `GET /api/imports`: paginated history; optional `import_type` and `status`.
- `GET /api/imports/{id}` and `GET /api/imports/{id}/status`: durable detail.
- `POST /api/imports/{id}/mapping`: replace the full reviewed configuration,
  revalidate staging, increment revision, optionally save a mapping template.
- `GET /api/imports/{id}/preview`: paginated original/normalized rows. `filter`
  accepts `all`, `valid`, `invalid`, `duplicates`, `unresolved`, `rejected`.
- `GET /api/imports/{id}/errors`: paginated row-level errors.
- `POST /api/imports/{id}/confirm`: body `{"revision": 2}`. Atomically save the
  reviewed rows; completed replays return the existing result, without rewrites.
- `POST /api/imports/{id}/cancel`: cancel uncommitted staging. Completed imports
  cannot be cancelled or undone through this endpoint.
- `GET /api/imports/mapping-templates`: current-store templates; optional
  `import_type`, normal pagination.
- `GET /api/imports/templates/products`, `/suppliers`, `/sales`: static CSV
  downloads, proper headers, `X-Sample-Data: demonstration-only`.
- `GET /api/imports/summary`: completed imports, most recent completion timestamp,
  lifetime imported historical-sales row count and failed imports.
- `GET /api/historical-sales/summary`: read-only observed daily aggregates.

All paginated operations accept `page` (default 1, maximum 1,000,000) and
`page_size` (default 20, maximum 100), returning
`{items,page,page_size,total,total_pages}`. History sorts newest ID first;
preview/errors sort source row number then stable ID. Rows start at 2 because
row 1 is the header. Blank rows do not become records; their physical row
positions remain visible. No uploaded source-file download endpoint exists.

## Upload bounds and content rules

The default file limit is 50 MiB (`IMPORT_MAX_BYTES`, may be lowered, maximum
50 MiB), with 5,000 nonempty data rows (`IMPORT_MAX_ROWS`, configurable 1-10,000),
100 columns and 4,000 characters per cell. Processing is synchronous and bounded;
there is no import worker or fictional asynchronous progress. Before multipart
parsing, ASGI middleware counts the actual streamed request body and rejects
bytes beyond the file limit plus 1 MiB multipart overhead, even with a missing
or forged Content-Length. File bytes are counted again while reading. Multipart
accepts one file and at most three text fields; temporary spools always close.

CSV must be comma-delimited UTF-8, with or without BOM, with a header and at least
one nonempty row. Standard CSV quoting and quoted newlines are supported;
malformed quoting, inconsistent row widths, duplicate/unsafe headers, invalid
UTF-8, NUL/control characters and executables renamed as spreadsheets are rejected.
Ownership and stock columns such as `store_id`, `product_id`, `category_id`,
`supplier_id`, `current_stock`, `remaining_quantity`, `received_quantity`,
`opening_stock` and `stock_quantity` are rejected. Initialize physical stock
through audited receiving/adjustments instead.

XLSX requires a real OOXML workbook with exactly one visible worksheet. It rejects
formulas, error cells, macros, embeddings, external links, DTD/entities, encrypted
ZIP members and unsafe member paths. ZIP members are capped at 1,000, total
expanded bytes at 100 MiB, per-member compression ratio at 200, and worksheet
dimensions at configured row/column limits before iteration. A streaming XML
preflight also checks actual ordered row/cell coordinates before openpyxl can
allocate sparse padding: duplicate, mismatched and out-of-range coordinates are
rejected. Underreported dimension hints cannot silently hide trailing records;
missing hints use validated actual bounds. Numeric nonfinite
cells are rejected before JSON staging. SKU, barcode, invoice and phone cells
must actually be text; formatting a numeric cell after losing leading zeros
cannot restore them. Spreadsheet dates may be real date cells or supported text;
numbers for dates are not guessed. Price/quantity numeric spreadsheet cells are
converted through decimal text and validated for exact supported precision.

No uploaded filename becomes a server path. Names with directory components are
rejected. Bytes remain bounded in memory/temporary private spools only; parsed
original values, normalized values, mappings and row errors are durably staged
as MySQL JSON/records. Raw source files are not retained or publicly served.
Pandas is not used to infer dtypes because that would discard identifier zeros.

## Mapping and the preview contract

Only exact canonical header matches are initially mapped; alternate names require
administrator selection. Mapping direction is expected field → exact CSV header.
A source column cannot map to multiple fields. Unknown fields/headers and
caller-controlled ownership are rejected. Required fields are checked after
mapping; missing columns yield durable row errors so an administrator can map
and validate before committing.

```json
{
  "columns": {"sku":"Product Code","name":"Product Name","category":"Category","selling_price":"Sale Price"},
  "existing_policy":"update",
  "allow_partial":false,
  "approved_categories":["Dairy"],
  "product_mappings":{},
  "rejected_rows":[],
  "date_format":"ISO",
  "template_name":"Reviewed POS export"
}
```

All configuration fields except `columns` have the defaults shown above (empty
approvals by default; policy `skip`; template name null). Saving a named template
stores only its canonical column mapping/date format, scoped by store/type/name.
Applying a template still requires explicit validation against the current file;
category approval, row rejections and product associations are never silently
reused from templates. Saving the same current-store/type/name updates that
template. Another store cannot read or use it through the API.

Detail/status responses include `id`, `store_id`, `import_type`,
`original_filename`, `file_checksum`, `source_system`, `status`, `revision`,
`columns`, `mapping`, `existing_policy`, `allow_partial`, `approved_categories`,
`product_mappings`, `rejected_rows`, `date_format`, `duplicate_of`, `warnings`,
`total_rows`, `valid_rows`, `invalid_rows`, `duplicate_rows`, `unresolved_rows`,
`create_rows`, `update_rows`, `skipped_rows`, `imported_rows`, `partial`,
`created_at`, `confirmed_at`, `completed_at` and safe `error_summary`. Timestamps
represent UTC. `valid_rows` includes safe duplicate skips. `duplicate_rows` and
the `duplicates` filter count safe skip duplicates; rejected duplicate keys and
conflicting values remain invalid rows with explicit duplicate/conflict error
codes and appear in the invalid filter. `rejected_rows` are
explicitly skipped and excluded from valid/invalid counters; totals are assessed
with that explicit rejection count. Completed partial imports include invalid/
unresolved rows in `skipped_rows` and visibly set `partial=true`.

Preview returns `{import: <detail>, items: [...], page, page_size, total,
total_pages}`. Each row has `row_number`, `original`, `normalized`, `status`
(`valid`, `invalid`, `duplicate`, `unresolved`, `rejected`), `action` (`create`,
`update`, `skip`, `reject`), `errors:[{field,code,message}]`,
`unresolved_category`, and `unresolved_product`. Normalized product/supplier
updates carry an internal target ID/hash to detect changes since preview.
The errors endpoint flattens `{row_number,field,code,message}`.

## Product and supplier rules

Product required columns: `sku,name,category,selling_price`. Optional:
`barcode,purchase_price,minimum_stock,unit,supplier,description`. Reuses existing
catalog schema validators, uniqueness checks, business writers and Decimal
contracts. New products default purchase price to 0.00, minimum stock to 0.000,
unit to `unit`, and active to true. Updates preserve existing inactive status and
unmapped/blank optional fields, including barcode, cost, threshold and description.
Imports never reactivate products or overwrite physical stock.

SKU is trimmed/uppercased, barcode is a trimmed string preserving zeros; duplicate
SKU/barcode within a file is rejected and existing store keys include inactive
records. File-level SKU/barcode/supplier tuple keys use cached MySQL collation
weights, matching the actual case/accent-insensitive catalog uniqueness instead
of approximating it with Python case folding. Category names resolve using the
current store's database collation.
Missing categories remain unresolved until their exact displayed names appear
in `approved_categories`; those categories are created only during confirmation.
New products/changed active associations require an active category. A supplier
name, when supplied, must resolve to exactly one active current-store supplier.
It is retained as provenance only: the existing Product model has no supplier
link, so the import neither invents one nor creates purchases/receipts.

Product policy: `skip` skips existing SKU after validation; `update` explicitly
updates allowed fields; `reject` reports existing SKU as a blocking row error.
Supplier columns: required `name`; optional `phone,email,address`. Existing
normalization validates/lowercases email and preserves/normalizes phone text.
Duplicate identity remains the existing `(name,email,phone)` tuple per store.
`skip` skips exact duplicates and creates new tuples; `reject` rejects exact
duplicates; `update` selects an exact tuple or one unambiguous current-store name,
then updates supplied nonblank fields. Ambiguous names and multiple rows targeting
one existing supplier are rejected. Shared names with different contacts remain
allowed under the existing catalog rules.

Catalog imports are atomic by default: any blocking error prevents all business
writes. `allow_partial=true` explicitly permits only valid product/supplier rows
to commit together; skipped invalid/unresolved rows, persisted errors and the
partial completion banner remain visible. A transaction failure still rolls back
all selected rows; partial policy never means hidden per-row commits.

## Historical sales and deduplication

Sales requires `date,invoice_number,line_number,quantity,unit_price` and at least
one mapped `sku` or `barcode`. Optional `discount` defaults to 0.00 and
`on_promotion` to false; promotion accepts true/false/1/0. ISO dates strictly use
`YYYY-MM-DD`; explicitly chosen DMY uses `DD/MM/YYYY`. Sale dates must fit MySQL's
1000-01-01 through 9999-12-31 range. Invalid calendar dates and
ambiguous guessing are rejected. Dates retain their original store-local day,
without UTC shifting. Missing days are never manufactured or filled with zeros.

Invoice numbers remain case-sensitive strings with leading zeros. Line numbers
are positive integers canonicalized as strings (`01` and `1` identify the same
line). Quantities must be positive DECIMAL(14,3); prices and discounts are
nonnegative DECIMAL(12,2). Discount means the **whole line's monetary discount**,
bounded by quantity × unit price. CSV decimals reject exponents, negative values,
NaN/infinity, precision loss and overflow, consistent with existing catalog rules.

Both supplied identifiers must agree if either resolves. Known SKU/barcode
disagreement or one known/one unknown is blocking; an administrator must correct
the file or explicitly use only one identifier column. When neither resolves,
`product_mappings:{"2":123}` may explicitly associate that source row to an
existing current-store product. Every provided mapping validates current-store
ownership, and a mapping cannot contradict already known source identifiers.
Unknown rows can instead be explicitly listed in
`rejected_rows`; they remain visible as rejected/skipped and completion is partial.
There is no general sales partial-import flag: every blocking error must first
be resolved or an individual row rejected. Inactive catalog products may be
referenced by genuine historical sales; no operational stock is changed.

Each row preserves store, product, sale date, source system, imported-history kind,
import ID and source row number. The uniqueness constraint is
`(store_id,source_system,invoice_number,line_number)` using case-sensitive source
and transaction strings. A repeated identical line is a visible skip; the same
key with different product/date/quantity/price/discount/promotion is a conflict,
never an overwrite. File SHA-256 is scoped by store/type for warnings and previous
import links; transaction-level deduplication also protects overlapping different
files. Source systems must be stable, honest identifiers: changing source names
for the same real export bypasses source-level identity, so operators must keep
one identifier for that source. Public benchmark/demo data belongs in a separate
store/source, never disguised as genuine transactions.

Confirmation locks the current store then import and referenced catalog rows,
revalidates against current locking reads, and compares the persisted preview
hash/revision. A changed preview is saved with a new revision and returns 409,
requiring review. All chosen category/catalog/sales writes and completed status
commit together. Database uniqueness guards concurrent confirmation and overlap.
Identical confirmation retries return the completed record. SQL/business failure
rolls back every business write and records safe FAILED status separately; a
failure recorder rechecks the lock so it cannot overwrite a concurrent winner,
cancellation or newer mapping. Cancellation preserves staged provenance.

States are durable `UPLOADED` (mapping or row errors), `READY`, `COMPLETED`,
`FAILED`, `CANCELLED`. `VALIDATING`/`IMPORTING` are reserved/synchronous states;
IMPORTING occurs within the final transaction and is never advertised as a
running background worker. Completed partial results remain truthful.

## Analytical reads

`GET /api/historical-sales/summary` optionally accepts `from_date`, `to_date`
(ISO inclusive calendar dates) and current-store `product_id`. Default range is
the 90 calendar days ending on the latest observed matching sale, or the store's
current date if empty. Explicit ranges cap at 366 inclusive days; no missing-date
zero fill occurs. Response:

```json
{"records":3,"units_sold":"6.000","total_sales":"1530.00","from_date":"2026-01-01","to_date":"2026-01-02","daily":[{"date":"2026-01-01","records":2,"units_sold":"3.000","total_sales":"710.00"},{"date":"2026-01-02","records":1,"units_sold":"3.000","total_sales":"820.00"}]}
```

Totals aggregate exact Decimal quantity × price minus line discount, with monetary
display rounded half-up to two decimals. These are observed analytical sales,
never forecasts, profit estimates or live POS transactions. Indexes support store/
date/product aggregation; future training can join category and group by week or
month without fabricating missing observations. Phase 6 reads this history through
the separate read-only experiment adapter below. Operational/live POS integration must preserve source provenance and define
an explicit deduplication boundary before combining it with this history.

HTTP failures: 413 byte/body limits; 422 malformed files, invalid mapping/body or
blocking preview; 409 stale revision/state or transaction-value conflict; 503
sanitized database/import transaction failure. No credentials, SQL, tracebacks or
private file paths are returned.

## Phase 6 ML experiments

All `/api/ml` endpoints require the existing Bearer token and a currently active
ADMIN membership. CASHIER receives 403. The server derives store scope; clients
cannot provide store IDs, source filesystem paths, estimator counts, arbitrary
hyperparameters or artifact upload content. Responses use `Cache-Control:
no-store`. Foreign or hidden IDs return the same 404 as missing records. Local
history runs are visible within their store; public benchmark runs additionally
belong to the initiating administrator. This rule also applies to model lists,
details, metrics, comparisons and stale recovery.

### Dataset review

- `GET /api/ml/datasets` returns `items` for `favorita` and `store_history`,
  `horizon:7`, and `presets:["development"]`.
- `GET /api/ml/datasets/eligibility?dataset_type=favorita` (or `store_history`)
  returns that source's current manifest.

A manifest contains `dataset_type`, `available`, `fingerprint` (SHA-256 or null),
`provenance`, `selection`, `quality`, `eligibility`, and a safe nullable `error`.
Quality includes raw-record/observation/series/store counts, first/last date,
missing calendar days, zero-sale rate and per-series coverage when audited.
`row_count`, `start_date`, and `end_date` alias observations/first/last date.
No data is represented by actual zero counts or null dates, never fabricated
history. Favorita before its first cache audit returns null counts and
`AUDIT_REQUIRED`, with worker validation required before any fitting.

Eligibility states are `UNAVAILABLE`, `INSUFFICIENT_DATA`, `BASELINE_ONLY`,
`XGBOOST_ELIGIBLE` and initial benchmark `AUDIT_REQUIRED`. `can_train` and
`reason` are authoritative. Defaults require 30 observed days per series for
baseline evaluation, 90 for XGBoost consideration, usable common origins and
sufficient contiguous 28-day feature windows. Thresholds are conservative
development heuristics, not accuracy guarantees. These reads create no run or
operational data.

### Queue one immutable intent

`POST /api/ml/training-runs` accepts only:

```json
{"dataset_type":"favorita","horizon":7,"preset":"development","request_key":"a-client-generated-uuid","data_fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
```

`request_key` is 8-64 ASCII alphanumeric/underscore/hyphen characters and begins
alphanumeric; a generated UUID is appropriate. `data_fingerprint` must be the
exact 64 lowercase hexadecimal digest returned by dataset review (the digest in
this example is a placeholder). Unknown fields are rejected. The only
supported horizon/preset are seven days / `development`.

New requests return 202 with durable run detail; repeating the same actor/store
key and identical intent returns 200 and that original run. Reusing a key with
different intent, a changed fingerprint or another globally active experiment
returns 409. Ineligible data returns 422. This endpoint persists QUEUED and
publishes the actual `smartstock.ml.train_model` task to Redis queue
`smartstock_ml`; a real separately started Celery worker is required. It never
runs training inside the HTTP request or fabricates progress. Broker failure
returns sanitized 503 and retains safe durable failure/worker state. After a
timeout, inspect history and retry the same key/body; do not manufacture another
intent for an uncertain request.

### Durable runs, recovery and results

- `GET /api/ml/training-runs?page=1&page_size=20` lists newest-first visible
  runs. `page` is 1-1,000,000; `page_size` is 1-100. Optional `status` accepts
  one of the eight durable stage names below; filtering also scopes pagination
  totals. Invalid status values return 422.
- `GET /api/ml/training-runs/{run_id}` returns visible run detail.
- `POST /api/ml/training-runs/recover-stale` returns `{"recovered":N}`.
  It fails expired visible leases only while no worker owns the global MySQL
  execution lock. It never cancels a healthy worker or automatically resubmits.
- `GET /api/ml/training-runs/{run_id}/metrics` returns completed evaluation
  metrics, candidates, selection, splits, quality, warnings and runtime.
- `GET /api/ml/training-runs/{run_id}/evaluation?page=1&page_size=50&split=test`
  returns saved comparisons; `split` optionally accepts `validation` or `test`.
- `GET /api/ml/models?page=1&page_size=20` lists visible inactive model versions.
- `GET /api/ml/models/{version_id}` returns one version's metadata.

Run detail includes `id`, `store_id`, `created_by_user_id`, `dataset_type`,
`provenance_label`, `dataset_fingerprint`, audited `dataset`, `request_key`,
`task_id`, immutable `configuration`, `status`/`stage`, `stage_history`, UTC
timestamps, nullable `runtime_seconds`/`error_summary`/`selected_candidate`/
`selection_reason`, quality `counts`, `splits`, nullable `model_version_id`, and
`is_stale`. Stages are QUEUED, VALIDATING, PREPROCESSING, TRAINING, EVALUATING,
SAVING and COMPLETED or FAILED. No percent-complete estimate is returned.
MySQL remains authoritative across API/worker restarts; completed/claimed task
redelivery cannot run a replacement experiment.

List/comparison envelopes are
`{items,page,page_size,total,total_pages}`. Each comparison has `split`,
`origin`, target `date`, `series_id`, observed `actual`, and a `predictions`
object keyed by evaluated candidate. Only actually observed future labels are
returned; no unknown date is filled with a target. All candidates share this
mask. The records are historical backtests, not an operational future forecast.

Metrics use `metrics.validation`, `metrics.test` and
`metrics.per_series.{validation,test}`. Each candidate has `mae`, `rmse`,
`wape`, `bias`, `bias_definition`, `observations`. WAPE is percentage absolute
error divided by absolute observed sales; a zero denominator returns null.
Bias means mean(predicted - actual), in sales units. Predictions are clipped
to nonnegative values before scoring. Candidate names are `last_observed`,
`moving_average_7`, `seasonal_naive_7`, and `xgboost` only when eligible.
The lowest pooled MAE over two validation origins selects the candidate before
the later test is scored; ties prefer the simpler baseline in that order.
`selection` includes candidate, metric and reason; a baseline may win.

Model detail includes version/run/store IDs, dataset/granularity/label,
`format` (`xgboost-json` or `baseline-json`), relative manifest/model references
and their SHA-256 checksums, features, encoders, hyperparameters, dependency
versions, metrics, selected candidate, runtime, creation time and
`activation_state:"EXPERIMENTAL_NOT_ACTIVATED"`. Artifact references are
metadata, not public download URLs or accepted arbitrary paths. An eligible
run may retain its evaluated XGBoost model even when validation selects a
baseline; the recorded winner remains the baseline. There is no activation,
production prediction, forecast persistence, reorder or stock-write endpoint.

Default development bounds: one global active experiment; 100 store series;
100,000 imported source lines; 5,000 evaluation comparisons / 5 MiB result JSON;
60 depth-3 XGBoost estimators, one CPU thread, seed 42; 1,800-second cooperative
job deadline; 10-second heartbeat and 120-second stale threshold. A blocking
native fit is checked after it returns; the Windows solo worker is a local
development configuration, not a production hard-kill timeout mechanism.

## Phase 7 reviewed store releases and seven-day forecasts

The existing Phase 6 experiment routes and response shapes remain available.
Their model versions stay `EXPERIMENTAL_NOT_ACTIVATED`; a separate reviewed
release is required for operational inference. The static
`/api/ml/models/active` route is registered before the existing dynamic model-ID
route. No public Favorita version can become an operational store release.

All fifteen serving operations below require a valid current-store **ADMIN**
membership, including reads. CASHIER receives 403. Unauthenticated callers
receive 401; foreign/missing IDs share 404. Store identity is derived from JWT
and current MySQL membership; bodies cannot select `store_id`. Responses use
`Cache-Control: no-store`. Unknown request fields are rejected. No filesystem
path, model upload, pickle or Joblib object is accepted.

### Current model and readiness

- `GET /api/ml/models/active` returns `{"active_release":null}` when no release
  is active; otherwise the value is current-store release detail.
- `GET /api/forecasts/eligibility` returns `status`, `can_generate`, `reason`,
  `horizon:7`, `supported_horizons:[7]`, `store_local_date`,
  `fully_observed_through`, `last_observed_date`, `attestation_required:true`,
  `history_fingerprint`, `catalog_fingerprint`, `products`, `warnings`,
  `active_release`, `policy`, and `import_url:"/app/imports/sales"`.

Readiness status is `INELIGIBLE`, `NO_ACTIVE_RELEASE`, `READY` or `STALE`.
Each product entry contains product ID/name/SKU, eligibility/reason, actual
observation count, last date and missing-day count. Missing-day count is null
when history is unknown. Empty history has no active model or fabricated
prediction. This GET reads readiness; it never trains, releases or forecasts.

The release source must match the exact evaluated history fingerprint and all
active catalog identities. Each product needs at least the configured baseline
history threshold, contiguous observed dates through a shared cutoff, complete
seven-day validation/test labels and the exact twenty-feature schema. Unknown
dates are not zero observations. Missing/inactive product histories are refused
as a whole rather than silently omitted.

### Create and inspect a separate deployment release

`POST /api/ml/models/{version_id}/release` accepts:

```json
{
  "request_key": "a-generated-stable-uuid",
  "data_fingerprint": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "as_of": "2026-11-03T09:00:00Z",
  "fully_observed_through": "2026-11-02",
  "horizon": 7,
  "review_acknowledged": true
}
```

These values illustrate the body shape; use the exact current readiness
fingerprint, current timestamp and genuinely complete store-local cutoff. The
timestamp must contain a UTC offset, cannot be in the future and must be within
fifteen minutes of server time. Operational cutoff must be store-local yesterday
and satisfy configured freshness; an export containing today's partial labels
is refused. Horizons 14/30 and noninteger horizons return 422.

The server requires a COMPLETED store-history run/version, unchanged owner,
verified evaluation manifest/native hashes, saved feature/configuration/runtime
versions, validation-only selected candidate, all baseline comparisons, per-SKU
accuracy/bias and explicit administrator risk review. Default fixed gates are
WAPE <= 50% and absolute mean signed bias / mean observed sales <= 0.25,
both pooled and per product for validation and test. Zero-observed evidence
requires zero error/bias. Test results gate review; they never choose or retune
the selected candidate. Operator-only environment settings configure limits
before requests, and each release snapshots its policy.

Immutable artifact metrics own selection and gates. Verification of their
MySQL JSON numerical copy permits only finite relative/absolute `1e-12`
double-roundtrip differences; nested keys/order and other JSON types stay
exact. This tolerance never chooses a model or relaxes a fixed threshold.
Artifact/source checksums remain byte-exact.

New intent returns 202 and persisted release detail. A real
`smartstock.ml.release_model` Celery task on `smartstock_ml` performs a new
CPU-only native refit through the declared cutoff when XGBoost won validation.
A baseline winner publishes the genuine frozen source/rule manifest, including
when an evaluated XGBoost file exists. No historical holdout is re-scored.
Publication uses a separate immutable release namespace and never overwrites
the Phase 6 evaluation directory. Completion is READY, never automatic ACTIVE.

- `GET /api/ml/releases?page=1&page_size=20` lists own-store releases.
- `GET /api/ml/releases/{release_id}` returns one own-store release.
- `POST /api/ml/releases/recover-stale` returns `{"recovered":N}`. It fails
  only expired own-store QUEUED/REFITTING leases while the shared ML execution
  lock is free. It refuses to interrupt a live worker or automatically retry.

Release detail contains IDs for release/source version/source run,
`selected_candidate`, `status`, `horizon`, `training_cutoff`, reviewed UTC
`as_of`, history/catalog fingerprints, `qa`, `policy`, warnings, safe error,
stage history and created/completed/activated timestamps; `is_stale` and
`can_activate` describe current lineage/date eligibility. Durable states are
QUEUED, REFITTING, READY, FAILED, ACTIVE and INACTIVE. STALE is a derived flag,
not a rewrite of an old completed artifact. There is no estimated progress
percentage. Action-time verification checks actual artifact bytes again.

### Explicit activation, deactivation and rollback

`POST /api/ml/releases/{release_id}/activate` and
`POST /api/ml/releases/{release_id}/deactivate` accept:

```json
{
  "request_key": "a-second-generated-stable-uuid",
  "reason": "Reviewed store cutoff, quality gates and signed bias",
  "review_acknowledged": true
}
```

Reason is 8-500 characters. Activation requires explicit acknowledgement,
READY/INACTIVE/ACTIVE state, current source/catalog/cutoff, and verified native
or baseline artifacts. Store-row locking and a unique nullable active horizon
allow one ACTIVE seven-day release per store. Replacing it records an audited
SUPERSEDE event and preserves the old release as INACTIVE. Deactivation records
an event and leaves forecasts/stock/history intact. An eligible prior INACTIVE
release can be reactivated explicitly for rollback; stale lineage is refused.
GET requests never activate or refit.

### Generate immutable seven-day estimates

`POST /api/forecasts/generate` accepts the release ID and same fresh as-of/source
contract:

```json
{
  "request_key": "a-third-generated-stable-uuid",
  "release_id": 42,
  "data_fingerprint": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "as_of": "2026-11-03T09:00:00Z",
  "fully_observed_through": "2026-11-02",
  "horizon": 7
}
```

IDs/dates/fingerprints here are illustrative. New intent returns 201 and an
atomic COMPLETED run with all seven dates for every eligible product. Inference
is bounded synchronous work: at most 100 products x seven steps using one CPU
thread. It verifies the release/source snapshot, uses frozen encoders and the
exact Phase 6 ordered features, and recursively feeds earlier predictions into
later lag/rolling windows. It never reads future actual outcomes. Values are
clipped nonnegative, required finite, rounded half-up at the boundary, and saved
as Decimal(14,3); API quantities remain strings.

- `GET /api/forecasts?page=1&page_size=20` lists own-store immutable runs.
- `GET /api/forecasts/{forecast_id}` returns one run and its product summaries,
  saved QA/release lineage, warnings, target and rounding policy.
- `GET /api/forecasts/{forecast_id}/points?page=1&page_size=50&product_id=ID`
  returns product ID/name/SKU, `forecast_date`, exact `predicted_quantity` and
  `qa_flags`. Foreign/missing product IDs return 404.

Run metadata includes `release_id`, `status:"COMPLETED"`, `horizon:7`, UTC
`as_of`, `fully_observed_through`, literal output date range, history/catalog
fingerprints and creation timestamp. The target is estimated observed sales,
not guaranteed demand, revenue or profit. A current forecast's first date can
be today. Persisted dates/results survive restart and are not relabelled or
recomputed on reads. No calibrated confidence interval is claimed.

### Read-only stock coverage assessment

`POST /api/reorder/assessments` accepts:

```json
{
  "request_key": "a-fourth-generated-stable-uuid",
  "forecast_id": 42,
  "product_id": 17,
  "lead_time_days": 2,
  "review_period_days": 3,
  "safety_stock": "1.250",
  "unit_step": "0.125",
  "full_day_planning_acknowledged": true
}
```

Illustrative assumptions must be entered and justified by the administrator.
Lead time is an integer 0-7; review period is 1-7; their sum cannot exceed seven.
Safety/unit-step values must be exact decimal strings with at most three
places; safety is nonnegative and unit step strictly positive. Omitted/null
assumptions remain UNKNOWN. No supplier mapping, lead time, inbound order or MOQ
is inferred from the existing supplier entity.

The service snapshots the existing inventory authority's physical/sellable/
expired quantities and initialization state, reads owned batch balances and
simulates FEFO through each requested day. A batch is usable on its expiry day;
unused residue expires before the following day. Each daily demand consumes
each batch at most once. Let U be summed uncovered daily forecast, R the final
remaining sellable stock, S explicit safety, and Q explicit quantity step:

```text
coverage_gap = U + max(0, S - R)
suggested_quantity = ceil(coverage_gap / Q) * Q
```

Only full forecast coverage, a fresh active own-store source, initialized
stock, known assumptions and explicit full-day planning acknowledgement produce
a provisional quantity. Missing inputs yield `INSUFFICIENT_INPUTS`; stale
release/forecast yields `STALE_FORECAST`; unknown stock yields
`UNINITIALIZED_STOCK`. Reasons remain explicit and unavailable quantity fields
are null. Successful status is `PROVISIONAL_MANUAL_REVIEW`; expiry loss adds a
SUPPLY_EXPIRING warning. No partial-day prorating or unknown inbound is invented.
The formula is a gross coverage gap, not an executable supplier order or a
guarantee that deliveries meet early shortages.

New assessment returns 201 with immutable assumptions, stock/batch snapshot,
coverage days, dated allocation, forecast total, expiry loss, coverage gap,
provisional quantity, reasons and warnings. Later stock changes require a new
explicitly reviewed assessment; old forecasts/assessments remain unchanged.

- `GET /api/reorder/assessments?page=1&page_size=20` lists own-store assessments.
- `GET /api/reorder/assessments/{assessment_id}` returns its saved snapshot.

### Intent replay, concurrency and safe errors

Except for explicit stale-lease recovery, each write request key is 8-64 ASCII alphanumeric/underscore/hyphen characters,
beginning alphanumeric, scoped to current store/actor/operation. Retrying the
identical key and payload returns the existing result with HTTP 200; conflicting
payload returns 409. Activation replays return their audited result without
reapplying an old action. An uncertain request should retain its original
timestamp, fingerprint, target ID and key; inspect persisted history before
creating a new intent. Shared MySQL admission serializes experiments/releases;
store-first locking and unique keys fence concurrent activation/generation.
`POST /api/ml/releases/recover-stale` has no body or request key; it is a
manual guarded recovery operation and never a new refit intent.

Unsupported/invalid inputs or unqualified evaluation return 422; stale source,
inactive model, changed lineage or intent conflict return 409 where applicable;
unavailable queue/artifact infrastructure returns a sanitized error. No operation
writes imported sales, products/prices, batches, movements, receipts or purchase
orders. Full policy and verification evidence are in [Phase 7](../phase-7.md).

## Phase 8 cash POS and audited returns

These nine operations derive store and actor from live authenticated membership.
ADMIN and CASHIER may search, quote and post cash sales; CASHIER reads only
their own receipts/history/linked returns. ADMIN reads all current-store sales
and alone performs financial returns and summaries. Missing authentication is
401, an unauthorized role is 403, and missing/foreign/another cashier's receipt
is 404. Private responses and POS domain errors use `Cache-Control: no-store`.
Safe domain errors include a machine-readable `code` beside `detail`; validation
errors retain the existing sanitized Pydantic shape.

`GET /api/pos/catalog/search` accepts `query` (up to 200 characters), `exact`
(default false), `page` (1-1,000,000) and `page_size` (1-100, default 20).
Manual search matches active current-store name/SKU/barcode; literal `%`/`_`
are escaped. Exact scans allow at most 100 printable characters and compare
barcode or uppercased SKU. Empty scans return an empty page. A match of more
than one distinct product returns 409 `AMBIGUOUS_SCAN`; it never chooses one
or creates a product. Nonempty scans containing control/invisible characters
are rejected. Leading-zero identifiers stay strings.

The page contains `items,page,page_size,total,total_pages`. Each item has
`id,name,sku,barcode,unit,selling_price,inventory_initialized,sellable_stock,
stock_status`. It contains no supplier cost or arbitrary store selector.

`POST /api/pos/sales/quote` accepts exactly:

```json
{"items":[{"product_id":123,"quantity":"0.750"}]}
```

One to one hundred input lines are allowed. Duplicate product scans aggregate
quantity, retaining first-seen product order. The quote returns `currency:PKR`,
`payment_method:CASH`, zero `tax`, exact `subtotal,total`, store-local
`store_date`, UTC `quoted_at`, warnings and items with product snapshots,
`quantity,unit_price,line_total,sellable_stock,inventory_initialized`. It does
not reserve or change stock. Posting must recheck every mutable value.

`POST /api/pos/sales` requires a stable store-scoped operation key and reviewed
server prices/total:

```json
{
  "idempotency_key":"cash-sale-immutable-client-operation-uuid",
  "items":[{"product_id":123,"quantity":"0.750","reviewed_unit_price":"280.00"}],
  "reviewed_total":"210.00",
  "cash_tendered":"250.00"
}
```

IDs are positive strict integers. Keys are 8-128 ASCII letters/digits plus
`_.:-`, beginning with a letter/digit, and case-sensitive. Quantities are
positive exact decimal strings/whole integers with at most three decimals,
maximum `99999999999.999`; money has at most two decimals, maximum
`9999999999.99`. JSON floating-point, booleans, exponent/nonfinite values,
negative/zero units and excessive scale/overflow reject with 422. Combined
duplicate quantities and computed line/sale amounts are bounded too. Duplicate
reviewed prices must agree. Quantities remain fractional for every product
unit; no integer-piece assumption is introduced.

The server derives current selling prices. Changed reviewed unit price or
total returns 409 `PRICE_CHANGED` and requires explicit review of a new quote.
Uninitialized stock is 422 `STOCK_NOT_INITIALIZED`; insufficient unexpired
stock is 409 `INSUFFICIENT_STOCK`; inactive product is 422 `INACTIVE_PRODUCT`.
Cash must cover the total; otherwise 422 `INSUFFICIENT_CASH`. Unknown fields,
including `store_id,created_by_user_id,role,total,discount,tax,payment_method`
and batch allocations, are rejected. Phase 8 permits only PKR cash, zero-tax
local development policy, no discounts/surcharges or payment authorization.

First successful posting is 201; same normalized intent/key is 200 with the
frozen original receipt. Same key/different intent is 409
`IDEMPOTENCY_CONFLICT`. Normalization preserves first-seen product order but
canonicalizes quantities/prices and merged scans. Reordering distinct lines
is a changed reviewed intent. Another cashier's key is indistinguishable 404.
MySQL deadlock/lock-timeout whole-transaction retry is bounded to three attempts;
exhaustion returns 503 `TRANSACTION_BUSY`. Keep the same key/payload after an
uncertain response and recover rather than silently inventing a new intent.

The receipt contains `id,store_id,receipt_number,idempotency_key,status,
source_kind,business_date,created_at,created_by_user_id,created_by_name,
store_name,currency,payment_method,subtotal,tax,total,cash_tendered,change,
items,returns,refunded_total,net_total`. Status/source are `COMPLETED/POS_LIVE`.
Each item contains `id,position,product_id,product_name,sku,barcode,unit,
quantity,unit_price,line_total,returned_quantity,refunded_amount,
returnable_quantity,allocations`. Each allocation has
`id,batch_id,batch_number,expiry_date,quantity,movement_id`. Those movements
are negative SALE records with actor and original document/lineage references.
All sale, allocation, ledger and batch writes commit atomically.

`GET /api/pos/sales` returns the normal paginated page and accepts optional
`search` (receipt/key, up to 200), ISO `date_from,date_to`, allowlisted
`sort_by:created_at|business_date|receipt_number|total` and
`sort_order:asc|desc` (default created_at descending). Cashier scope applies
to both rows and counts. Dates are actual store-local observed dates from
1900 through today; reversed or invalid dates reject with 422.

`GET /api/pos/sales/recover?idempotency_key=...` resolves the caller-permitted
current-store receipt. It appears before the dynamic ID route.
`GET /api/pos/sales/{sale_id}` returns original immutable sale snapshots plus
linked returns and updated aggregate refunded/net/returnable values. GET
recovery likewise shows linked evidence; POST replay stays the original frozen
checkout result even after returns. There is no sale edit/delete/void endpoint.
Browser print styling uses this receipt; no printer-driver API is claimed.

`GET /api/pos/sales/{sale_id}/returns` returns `{"items":[...]}` under the
same own-receipt/admin scope. ADMIN
`POST /api/pos/sales/{sale_id}/returns` accepts exactly:

```json
{
  "idempotency_key":"cash-return-separate-immutable-operation-uuid",
  "reason":"Customer return reviewed at the originating receipt",
  "items":[{"sale_item_id":456,"quantity":"0.250","restock":true,"condition":"SELLABLE"}]
}
```

Reason is 3-1000 printable characters; one to one hundred distinct original
sale lines, positive exact three-decimal quantities, strict boolean `restock`
and condition `SELLABLE|DAMAGED|EXPIRED|OTHER` are required. A line must belong
to the exact originating sale. No client refund, product, actor or batch
assignment is accepted. Only SELLABLE may request restocking, and the current
original product/batch must still be active/unexpired and within capacity.
Damaged/expired/other nonrestock returns save lineage/refund with no positive
movement or stock increase. No replacement batch is invented.

Cumulative return quantities include nonrestocked returns and cannot exceed
sold units. Refund is the rounded cumulative share of the original line total
minus previous refunds, conserving the final cent across fractional partials.
Original sale allocations supply the lineage in recorded order. Different
concurrent returns cannot over-refund/restock the same remaining entitlement.
New return is 201; identical own-scope key replay is 200; changed payload/key
conflicts 409. Over-return is 409 `RETURN_EXCEEDS_SALE`; ineligible restoration
is 422 `RETURN_NOT_SELLABLE`. An uncertain return keeps its separate key.

Return response fields are `id,sale_id,idempotency_key,reason,business_date,
created_at,created_by_user_id,created_by_name,refund_amount,payment_method,
items`. Each item has `id,sale_item_id,product_id,quantity,refund_amount,
restock,condition,allocations`. Allocations contain
`id,sale_allocation_id,batch_id,quantity,restocked,movement_id`; movement is
null for nonrestock, or a positive RETURN movement for physical restoration.
The CASH refund record does not imply a third-party provider processed money.

ADMIN `GET /api/pos/summary` accepts ISO `date_from,date_to`, defaulting today,
with at most 366 inclusive store-local dates. It returns
`date_from,date_to,timezone,source_kind,sale_count,gross_sales,refund_amount,
net_sales,sold_units,returned_units,net_units,observed_days,products,
product_days,warnings`. Daily rows include `business_date` and aggregate
fields; product rows add `product_id,product_name,sku`; product/day rows have
both. Gross is actual posted line value before returns, net subtracts actual
cash refund events. Refunds use the return date; a refund-only day can be
negative net value/units. No absent day/product is synthesized as zero demand.

POS_LIVE remains separate from IMPORTED_HISTORY. No POS row is copied into
`historical_sales`, no import deducts inventory, and existing model training
adapters/artifacts/forecast/assessment snapshots are unchanged. Phase 8 has no
day-close endpoint. Phase 9 below adds audited coverage evidence and overlap
review; it does not create a register settlement ledger. See
[Phase 8](../phase-8.md) for locking, real concurrency/HTTP/restart verification,
preservation and operational limitations.

## Phase 9 audited sales-source quality and disconnected previews

All eighteen operations below require a valid JWT and a currently active
**ADMIN** membership in the current store. CASHIER receives 403; missing or
foreign source/case/preview identities receive indistinguishable 404 responses.
The server derives the actor and store; request bodies cannot provide a
`store_id`, actor or role. Private responses, including errors, carry
`Cache-Control: no-store`. All GET operations are read-only, including candidate
detection and stale-state evaluation. They do not seed sources or audit rows.

The prefix is `/api/data-quality`:

- `GET /sources`: paginated registered sources plus `discovered` unregistered
  source identities. Discovery never promotes a source to genuine retail data.
- `POST /sources`: audited registration of a stable source identity.
- `PATCH /sources/{source_id}`: reviewed replacement of mutable policy fields.
- `GET /sources/{source_id}/events`: paginated immutable source-policy audit.
- `GET /days`: paginated local-calendar day observations and coverage states.
- `GET /days/{local_date}`: current evidence, products, fingerprints and audit.
- `POST /days/{local_date}/review`: versioned explicit evidence review.
- `POST /days/{local_date}/reopen`: audited supersession of reviewed evidence.
- `GET /days/{local_date}/events`: paginated immutable coverage audit.
- `GET /overlaps`: deterministic candidate list, including virtual candidates.
- `POST /overlaps/scan`: explicitly persist candidates and the scan intent.
- `GET /overlaps/{case_id}`: one persisted current-store candidate and audit.
- `POST /overlaps/{case_id}/resolve`: reviewed inclusion/exclusion decision.
- `GET /overlaps/{case_id}/events`: paginated immutable decision audit.
- `GET /reconciliation`: separate imported, POS and return-event aggregates.
- `POST /training-preview`: persist a bounded immutable analytical snapshot.
- `GET /training-preview/{preview_id}`: stored observations plus current
  derived staleness; no training, activation or operational write.
- `GET /summary`: bounded source, unresolved-overlap and coverage counts.

`date_from,date_to` are required for day lists, overlap lists and
reconciliation. Summary defaults to the current store-local day and preceding
six days. All ranges are ordered and contain at most **31 inclusive local
dates**. Lists accept `page` (default 1, maximum 1,000,000) and `page_size`
(1-100; default 20, or 100 for sources), returning
`items,total,page,page_size`. Overlaps additionally accept
`status=OPEN|RESOLVED`. Ordering is server-defined, with no free-form SQL sort.
Case IDs are deterministic lowercase 64-character SHA-256 strings.

Analysis refuses oversized requests rather than truncating their evidence:
at most **5,000 combined imported/POS-line/return-line facts**, 5,000 selected
timestamped stock movements, **100 current-store products**, **1,000 candidate
pairs**, **1,000 product/date preview cells**, and **20 selected source IDs**.
Registry and imported-source discovery are bounded at 100 identities each;
discovery may also include the single known live POS channel. Narrow
the range when `409 ANALYSIS_LIMIT` occurs. This is not an all-history export.

### Review intents, conflicts and audit pages

Every reviewed mutation, scan and snapshot creation requires an
`idempotency_key` and printable `reason` (3-1,000 characters). Keys use the
existing inventory/POS syntax: 8-128 case-sensitive ASCII letters/digits plus
`_.:-`, beginning with a letter or digit. Keys are unique across quality
operations within a store. The operation name and normalized request digest
are persisted atomically with the result.

The first POST returns 201; the identical key/content returns 200 with the
**original audited result**, even if a later operation changed current policy
or reopened a day. PATCH returns 200. Replays never restore the old state.
After a replay, fetch current source/day/preview GET data before displaying its
current status. Reusing a key with different content returns
`409 IDEMPOTENCY_CONFLICT`. Keep the same intent after an uncertain response.

Source updates, day reviews/reopens and case resolutions require
`expected_version`. An unreviewed day starts at version 0; registered sources,
persisted cases and reviewed days start at 1. Stale versions return
`409 VERSION_CONFLICT`. Day review/reopen and overlap decisions also require a
fresh `source_fingerprint` from that **single day's** GET detail. Scan and
preview requests use the fingerprint from reconciliation for the **exact
requested range**. Changed facts/policies return `409 SOURCE_STALE`; operators
must refresh and explicitly review again. A resolution changes the fingerprint.

Source/day/case detail embeds the latest twenty immutable events in ascending
version order, with `events_total` and `events_path`. The three `/events`
operations expose the complete history using ordinary bounded pagination,
ordered by ascending version. Ownership is checked before event queries.
Events identify the actor, action, reason, version, evidence, saved snapshot,
UTC timestamp and `content_hash`. Prior state/evidence remains in the audit;
GET staleness detection never appends an event or overwrites reviewer evidence.

Domain errors return sanitized `detail,code` fields. Invalid input is 422;
bounded-analysis, stale/version/intent conflicts are 409. MySQL 1205/1213 retry
at most three whole transactions; exhaustion returns 503 `TRANSACTION_BUSY`.

### Source registry and explicit policy

`POST /sources` accepts `idempotency_key,reason,source_system,source_kind,
label,classification,enabled,required_daily,scope,invoice_namespace,
verification_reference`. `source_kind` is `POS_LIVE|IMPORTED_HISTORY`;
`classification` is `TEST|UNVERIFIED|VERIFIED_REAL`. The existing live channel
has the fixed identity `LIVE_SMARTSTOCK_POS`. An imported feed cannot borrow
that identity. Other stable source identifiers contain 1-64 ASCII letters,
digits or `_.:-`, beginning with a letter or digit.

Labels contain 1-150 printable characters and register/source `scope` contains
3-200. `enabled` and `required_daily` are strict booleans, defaulting true.
`invoice_namespace` defaults to `UNMAPPED`; an imported feed may explicitly
declare `SMARTSTOCK_RECEIPT` with an evidence reference. `VERIFIED_REAL` also
requires a verification reference of at least three characters. Optional
references allow empty strings, contain at most 500 characters and reject raw
control characters. Source identity and kind are immutable; PATCH accepts
the mutable policy fields plus `idempotency_key,reason,expected_version`.

Known delimited TEST/DEMO/SYNTHETIC/BENCHMARK/FAVORITA identities or labels
cannot be promoted to `VERIFIED_REAL`. Existing
`SMARTSTOCK_TEST_GROCERY_V2` imports remain explicitly TEST/UNVERIFIED until
registered honestly. Test identity verification can support an explicitly
synthetic coverage fixture; it cannot make that source genuine ML history.
Every source label/policy change appends an immutable event.

### Day evidence, stale reviews and true zeros

`POST /days/{local_date}/review` accepts:

```json
{
  "idempotency_key":"quality-day-review-stable-uuid",
  "reason":"Reviewed documented source close and export references",
  "expected_version":0,
  "source_fingerprint":"<64 lowercase hex characters from this day GET>",
  "status":"VERIFIED_COMPLETE",
  "store_open":true,
  "all_required_sources_accounted":true,
  "scope_attestation":"All expected registers and external feeds were reviewed",
  "closure_reference":"",
  "known_interruptions":false,
  "applicable_product_ids":[123],
  "expected_sources":[{
    "source_id":12,
    "scope":"register A and reviewed external feed",
    "covered_from":"2026-11-06",
    "covered_to":"2026-11-06",
    "verified":true,
    "missing":false,
    "close_reference":"operator-owned close/export evidence reference"
  }]
}
```

IDs/dates are illustrative, and the fingerprint placeholder must be replaced.
Allowed submitted statuses are `UNKNOWN|INCOMPLETE|VERIFIED_COMPLETE`.
The current partial day and future days cannot be verified complete. Dates
use the database store timezone, with the established Asia/Karachi fallback;
CSV local dates never undergo an accidental UTC-day conversion.

Complete evidence must account for every enabled required source and every
observed source. Every observed stream must be registered. Each expected
source must be enabled, identity-reviewed rather than UNVERIFIED, have the
matching declared scope, a covered range containing the day, a verified close
or export reference, and no missing evidence. Interruptions or an unaccounted
source block completeness. Unresolved overlap cases also block it. A closed
day needs closure evidence and cannot contradict recorded gross sales.
These are audited administrator attestations, not an automatically generated
register-close/settlement ledger.

`applicable_product_ids` defaults to an empty list and allows at most 100
distinct current-store IDs. The day detail includes bounded
`products:[{id,sku,name,is_active}]` for explicit historical-applicability
selection. Current catalog presence alone does not establish historical
assortment. A `VERIFIED_ZERO` product/day requires an explicitly applicable
product, a fresh verified-complete **open** day and **no actual positive
imported or POS fact** for that product/day. A missing date, an excluded
positive observation, an unattested product or a closed day never supplies
a training zero. Closed days retain `CLOSED`/null observations.

Day GET returns `status,effective_status,version,source_fingerprint,
reviewed_fingerprint,policy_fingerprint,evidence,observed,
unresolved_overlaps,products,events,warnings`. An absent review is UNKNOWN at
version 0. Effective status can be CONFLICT or STALE. Late sales/imports/
returns, product identity or relevant stock-context changes, source-policy
changes and overlap decisions invalidate the saved fingerprint. Original
review events and their evidence remain unchanged. Reopen accepts only
`idempotency_key,reason,expected_version,source_fingerprint`, appends a
REOPEN event and changes current status to REOPENED.

### Candidates, decisions and reconciliation

Candidates conservatively pair imported and POS facts sharing product identity
and local business date. Quantity and unit-price snapshots are supporting
evidence only. A reviewed `SMARTSTOCK_RECEIPT` namespace plus matching receipt
and line strengthens the label to `EXPLICIT_RECEIPT_MAPPING`; other candidates
are `POSSIBLE_MATCH`. Neither label proves duplication. Separate invoice
namespaces and identical-looking genuine sales are never silently merged.

GET lists can return `persisted:false` candidates with stable deterministic
IDs. `POST /overlaps/scan` accepts `idempotency_key,reason,date_from,date_to,
source_fingerprint` and persists those cases without changing source facts.
Detail, audit and resolution require a persisted case. Resolve accepts
`idempotency_key,reason,expected_version,source_fingerprint,decision,
evidence_reference`; the reference contains 3-500 printable characters.
Decisions are `DISTINCT`, `DUPLICATE_EXCLUDE_IMPORTED`,
`DUPLICATE_EXCLUDE_POS` or `EXCLUDE_BOTH`. They append audit decisions and
analytics policy, never edit/delete a receipt or imported line.

Unresolved candidates block preview readiness. Decisions apply globally to
immutable fact identities, not independently summed candidate pairs. A
duplicate-connected component may retain at most one fact; contradictory
include/exclude decisions or two retained exports of one POS item refuse
aggregation. Multiple retained imported namespaces for the same product/day
also refuse aggregation: Phase 9 has no import-to-import resolution workflow.
An explicit single-source policy remains visible, with exclusion reasons.
Split/aggregated representations may remain blocked pending a separately
reviewed group-reconciliation contract.

Reconciliation returns `imported:{gross_units,line_count}` separately from
`pos:{gross_units,line_count,return_units,refund_amount}`, plus
`overlaps:{total,unresolved}`, days, fingerprints, policy explanation and
warnings. It publishes no trusted imported-plus-POS blended total. Returns
and cash refunds use their return event date; they never rewrite the original
sale date or silently reduce gross training observations.

### Frozen normalized preview contract

`POST /training-preview` accepts exactly `idempotency_key,reason,date_from,
date_to,source_ids,source_fingerprint`. Source IDs are unique, sorted by the
server and belong to the current store. It writes only quality snapshot/intent
metadata. It cannot train, activate a model, create a forecast or change
inventory. Snapshot metadata includes:

```json
{
  "contract_version":"smartstock.observed-sales.v1",
  "target_kind":"OBSERVED_SALES",
  "returns_policy":"SEPARATE_RETURN_EVENT_DATE",
  "training_connected":false
}
```

The response adds `id,created_at,status,date_from,date_to,store_id,timezone,
source_ids,selected_source_policy,source_fingerprint,policy_fingerprint,
coverage_fingerprint,checksum,rows,blockers,warnings,stale,
current_fingerprint`. Status is `INELIGIBLE`, `REQUIRES_REVIEW` or
`ELIGIBLE_PREVIEW_ONLY`; the last value is never Phase 6 training eligibility.
TEST/UNVERIFIED/disabled selected sources remain ineligible. Unknown, incomplete,
conflicted, stale, closed, ambiguous or excluded-positive observations are
explicitly blocked/review-required; absent observations remain null.

Rows contain `local_date,store_id,product_id,sku,product_active,quantity,
observed_kind,selected_sources,source_lineage,exclusions,coverage_status,
pos_return_quantity,stock_context,warnings`. Quantities are exact Decimal
strings or null. Observed kinds are `OBSERVED_SALES|VERIFIED_ZERO|UNKNOWN|CLOSED`.
Lineage includes immutable source IDs, import row/invoice/line identity or POS
receipt/item identity, inclusion flags and documented exclusions. POS SKU
snapshots remain available alongside current catalog identity. Returns are
separate quantities, never negative demand labels.

`stock_context.status` is UNKNOWN or PARTIAL, with timestamped movement counts,
first recorded tracking time, damage/expiry-disposal units and warnings. No
movement prehistory, exact historical opening balance, full-day in-stock state
or lost demand is inferred from a current batch balance or a dated snapshot.
These warnings remain present even when daily sales coverage is verified.

The frozen checksum is SHA-256 of UTF-8 canonical JSON with sorted keys,
compact separators and non-ASCII text preserved, calculated **before** adding
`id,created_at,checksum`. Its normalized input includes the initial
`stale:false,current_fingerprint` fields and versioned contract metadata.
GET preserves the saved rows, selected policy, hashes and checksum, and derives
current `stale,current_fingerprint` separately. Source/policy changes or a
coverage review/reopen can stale a snapshot; they never rewrite it. Verify a
checksum against the original saved normalized content, not a later GET with
derived stale fields substituted.

Phase 6 PUBLIC_FAVORITA/STORE_HISTORY adapters and Phase 7 seven-day release,
activation, forecasting and reorder rules remain unchanged. A quality preview
does not establish sufficient continuous genuine retail history. No POS-source
training integration, zero filling, retraining, model activation or 14/30-day
forecast support is introduced. See [Phase 9](../phase-9.md) for verified test,
HTTP/restart, preservation and manual-review evidence.

## Phase 10 approved reviewed-sales datasets and evaluated training

The new explicit ML origin is **`reviewed_sales`**, labelled **QUALITY-REVIEWED
OBSERVED SALES**. It fits the existing sixteen-character origin columns.
It is separate from `store_history` and `favorita`; their extraction and source
meanings do not change. Phase 9 snapshots retain their 31-day limit,
`smartstock.observed-sales.v1` contract and `training_connected:false` forever.
They are not promoted by changing a flag. The new multiwindow contract is
`smartstock.reviewed-observed-sales.v1`.

All six new operations require current-store ADMIN authorization, bounded
pagination and private `Cache-Control: no-store` responses, including errors.
CASHIER receives 403, unauthenticated callers 401, and missing/foreign dataset
or selected native identities receive indistinguishable 404 responses:

- `GET /api/ml/reviewed-datasets`: list stored assessments/approvals.
- `POST /api/ml/reviewed-datasets/assess`: explicitly assess and persist a
  complete immutable finite-scope manifest; never approve or train implicitly.
- `GET /api/ml/reviewed-datasets/{dataset_id}`: stored lineage summary and
  current derived freshness/approval/training state.
- `POST /api/ml/reviewed-datasets/{dataset_id}/approve`: separate reviewed,
  versioned approval with explicit evidence and historical-unit acknowledgement.
- `GET /api/ml/reviewed-datasets/{dataset_id}/lineage`: complete paginated
  product/date cells, retained/excluded native references and blockers.
- `GET /api/ml/reviewed-datasets/{dataset_id}/events`: paginated immutable
  assessment, approval and separate training-submission events.

Lists use `page` (default 1, maximum 1,000,000), `page_size` (1-100, default
20; lineage defaults to 50), and return `items,total,page,page_size`.
Dataset lists optionally filter stored `status=INELIGIBLE|AWAITING_APPROVAL|APPROVED`.
Lineage optionally filters `product_id`, ISO `date_from,date_to` and
`state=ALL|BLOCKED`. Foreign/unselected product scope is 404. No request can
choose a store, actor, filesystem path, source classification override or
synthetic-training bypass.

### Declare scope and inspect the assessment

Assessment accepts exactly:

```json
{
  "idempotency_key":"reviewed-assessment-stable-uuid",
  "reason":"Review the selected source records and external unit evidence",
  "date_from":"2026-06-20",
  "date_to":"2026-11-06",
  "source_ids":[12],
  "products":[{
    "product_id":123,
    "sku":"GROCERY-SKU-123",
    "unit":"kg",
    "identity_evidence_reference":"operator-owned historical SKU/unit evidence"
  }]
}
```

The IDs and dates are illustrative, not seeded source records. Select one to
twenty distinct current-store registered sources and one to twenty distinct
products. SKU (1-100 characters) and unit (1-32) must match the declared current
catalog identity. Each product needs a printable external historical identity/
unit evidence reference of 3-500 characters. Native POS SKU/unit snapshots must
agree; imported source row normalization must retain the matching product/SKU.
Historical import rows have no native historical unit field, so that limitation
requires explicit external evidence and a separate approval acknowledgement;
current catalog units alone are not proof. Barcodes remain text and are never
coerced into product identity or target quantities.

The date range contains at most **366 inclusive store-local days**. The server
tiles it deterministically into consecutive **31-day blocks plus the final
remainder**, preserving Phase 9's existing per-window bounds. A 140-day range
has 31+31+31+31+16 days. Windows/cells cannot overlap, reorder, skip a seam or
silently disappear. Every selected product has exactly one cell on every date.
Full-run bounds are **20 products**, **50,000 source facts** and **16 MiB** of
complete manifest metadata; each window retains the **5,000-fact**, **1,000-cell**,
**1,000-candidate**, **100-product catalog** bounds inherited from Phase 9.
Oversized requests explicitly refuse rather than truncate.

Every admitted cell needs fresh VERIFIED_COMPLETE, OPEN, prior-day coverage.
Current/future dates, missing/closed/stale coverage, unresolved or contradictory
overlap, ambiguous multiple imported namespaces and unknown labels block
approval/training. A zero additionally needs explicit historical applicability
and no actual positive fact; exclusions never create zeros. Gross observations
retain exact Decimal strings, with returns separately on their event dates.
No interpolation, forward fill, unknown-to-zero conversion or latent-demand
correction is performed. Stock context remains UNKNOWN/PARTIAL and its warnings
remain visible. TEST/UNVERIFIED/disabled sources and test/demo/benchmark source
identities or labels cannot enter real training, even after an approval click.

An assessment response includes `id,store_id,dataset_type,provenance_label,
status,effective_status,version,manifest_hash,data_fingerprint,
source_fingerprint,catalog_fingerprint,date_from,date_to,timezone,created_at,
approved_at,created_by_user_id,products,sources,counts,eligibility,
evaluation_windows,blockers,blockers_total,blockers_truncated,warnings,
stale,stale_reasons,can_approve,can_train,approval,release_support,events,
events_total,events_path,blocks`. The dataset `data_fingerprint` equals its
immutable `manifest_hash`. Stored statuses are INELIGIBLE, AWAITING_APPROVAL
or APPROVED; current effective status can be STALE without overwriting the
snapshot or old audit evidence. A stale dataset requires a new assessment
and approval, not an edit to its original cells.

`counts` reports days, products, cells, observed/verified-zero cells,
included/excluded/raw facts and blocks. `eligibility` retains the existing
30-day baseline and 90-day XGBoost defaults, plus real calendar/lag-window
checks. The preferred history is 140 contiguous reviewed days; these defaults
are not accuracy guarantees. Planned windows identify two validation origins
and one later test origin, with all twenty ordered existing features. Shorter
than 28 declared days produces empty planned origins and a null test origin.
These are proposed evaluation windows, not fabricated completed backtests.

Detailed summaries expose the first 100 blockers with explicit total/truncated
flags; the complete bounded cell grid and blockers remain available through
lineage pagination. Each lineage cell includes local date/product/SKU/unit,
quantity or null, observed kind, coverage ID/version/fingerprint, original
import-row or POS-item references, inclusion/exclusion reasons, separate return
quantity, stock context and warnings. Aggregate manifest and per-block SHA-256
hashes use canonical UTF-8 JSON with sorted keys, compact separators, preserved
non-ASCII text and no nonfinite numbers. Integrity verification checks exact
tiling, cells, indexed metadata, scope and native-junction snapshots before use.

### Approve, then separately request evaluation

Approval accepts exactly `idempotency_key,reason,expected_version,manifest_hash,
review_acknowledged,unit_identity_acknowledged,evidence_reference`. Both
acknowledgements must be strict boolean true. The reference contains 3-500
printable characters. Only a fresh eligible AWAITING_APPROVAL assessment can
be approved. Initial assessment audit version is 1; approval appends version 2.
Subsequent training-submission audit versions do not retarget the approved
manifest or change the original approval version.

Assessment/approval intents are scoped to actor and store; keys use the existing
8-128-character inventory syntax and reasons contain 3-1,000 printable
characters. New POST is 201, identical intent replay 200 with its original
audited response. Changed content under the same key is
`409 IDEMPOTENCY_CONFLICT`; stale optimistic versions are
`409 VERSION_CONFLICT`. A manifest mismatch/stale source or corrupt stored
lineage returns actionable `MANIFEST_CONFLICT`, `DATASET_STALE` or
`MANIFEST_CORRUPT` errors. Refetch GET detail after an uncertain write/replay to
display current state. Audits embed the latest twenty chronological events;
the `/events` endpoint exposes all versions through bounded pagination.

The existing `POST /api/ml/training-runs` is extended only by an explicit new
origin and pinned dataset ID; there is no duplicate training-submit endpoint:

```json
{
  "dataset_type":"reviewed_sales",
  "reviewed_dataset_id":456,
  "data_fingerprint":"<approved immutable manifest SHA-256>",
  "horizon":7,
  "preset":"development",
  "request_key":"reviewed-training-stable-uuid"
}
```

Replace the hash placeholder with the actual approved hash. This is a separate
confirmed action, returning 202 for a newly queued experiment or 200 for its
original intent replay. Existing `favorita`/`store_history` bodies remain
unchanged and reject an unrelated reviewed dataset ID. No latest-approved
dataset is automatically selected. Legacy source eligibility listings retain
their original origins; the new workspace obtains explicit assessed-dataset
eligibility from its dedicated detail API.

Native same-store training links bind each reviewed run to the approved dataset,
hash and approval version. Admission commits run, link, submission audit and
frozen retry result together, then publishes to the existing Redis/Celery queue.
Runs/models expose `reviewed_dataset_id,reviewed_manifest_hash,release_support`
and the distinct reviewed-source badge. Queue uncertainty never generates a new
key automatically; fetch persisted run status to see its actual current stage.

Freshness and authorization are revalidated at admission, worker claim, before
fitting, under publication locks and before result/model registration. Store
first and bounded ordered catalog locks prevent concurrent catalog identity
edits from slipping behind an authentication repeatable-read snapshot. Current
ADMIN membership, explicit native approval link and exact dataset hash remain
required. Only MySQL 1205/1213 retry whole admissions, at most three attempts.
Workers retain existing leases, CPU admission and duplicate-delivery fencing.
Artifact paths/checksums/dependencies and native feature identities are checked;
reviewed files cannot use symlinks or directory junctions.

The unchanged evaluator uses exact calendar lags 1/7/14/28, strictly past rolling
windows 7/14/28, two validation origins at end-21/end-14, one untouched test
origin at end-7, and validation MAE selection among the existing three baselines
and eligible CPU XGBoost. Decimal-to-float64 conversion occurs explicitly at
the existing model boundary. No test-set selection, reduced minimum, extra
feature, source auto-switch or benchmark accuracy reuse is introduced.

### Explicit release boundary

Reviewed-origin responses report `release_support.supported:false` with code
**`REVIEWED_RELEASE_UNSUPPORTED`**. A reviewed evaluation cannot enter Phase 7
release/refit/activation/inference in this phase. That path still embeds legacy
source/refit/inference provenance and needs its own independently reviewed
extension. Refusal occurs before creating a release; successful evaluation
never activates anything. Existing store-history seven-day releases, immutable
forecasts and provisional stock coverage remain unchanged. No 14/30-day
forecast support or procurement is added. See [Phase 10](../phase-10.md) for
actual tests, live verification, preservation and known limitations.

