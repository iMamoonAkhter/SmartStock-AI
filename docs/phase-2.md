# Phase 2: schema, authentication and store permissions

Phase 2 builds on the existing local infrastructure without replacing projects,
environments, datasets, credentials, volumes, or the Express integration service.
MySQL remains `127.0.0.1:23306` from Windows and `mysql:3306` inside Compose;
Redis remains on loopback port 6379.

## Database and migration

The reviewed initial migration is `20261030_01`. The pre-flight database had no
business tables or records. Its additive upgrade created:

- `stores`
- `users`
- `store_memberships`
- `categories`
- `suppliers`
- `products`
- `inventory_batches`
- `stock_movements`

Alembic also maintains `alembic_version`. No migration runs at API startup, and
no code/test substitutes `Base.metadata.create_all()` for migrations. The initial
upgrade refuses an unexpected existing business schema rather than replacing it.
No downgrade, database reset, volume deletion, or destructive schema operation
was executed.

Monetary columns use DECIMAL(12,2); stock quantities use DECIMAL(14,3), including
signed movement changes. Business timestamps are naive UTC in storage, with
UTC server defaults and Python UTC update values. Category names, SKUs, and
non-null barcodes are unique within a store. MySQL permits multiple null barcodes.
Composite foreign keys enforce store ownership for categories, products,
suppliers, batches, and movement creators. A batch on a movement must also refer
to that movement's product. Relationships do not cascade-delete business records.
These inventory tables have no business-operation APIs in Phase 2.

## Authentication and authorization

Passwords use pwdlib's Argon2 implementation. Newly created passwords require
12-128 characters with uppercase, lowercase, number and symbol, without control
characters. Email is validated and normalized to lowercase; store codes are
trimmed and normalized to uppercase. Password input is never trimmed.

JWTs use a fixed HS256 algorithm, a private environment signing key, an issuer
and audience, user subject, current store ID, issue time and expiration. The
default lifetime is 30 minutes, configurable from 1 to 120 minutes. Protected
requests re-read the current user, store and membership from MySQL, so disabled
records and changed roles take effect even for an existing signed token.
The JWT does not grant authority through a cached role claim.

- ADMIN can read current identity/store, list members of the current store,
  and create a new CASHIER account for that store.
- CASHIER can read current identity/store and the protected workspace/profile/
  status pages. Administrative endpoints return HTTP 403.
- The cashier creation API accepts no role or arbitrary store ID. A duplicate
  global email receives a generic HTTP 409; it never attaches an existing account,
  resets a password, or promotes a membership.
- Login failures use the same generic HTTP 401 for wrong credentials, unknown
  users/stores, and disabled user/store/membership. Unknown users still incur
  password-hash verification work. Responses never serialize password hashes.
- Validation errors omit input/context fields; database errors are sanitized.
  Tokens, passwords and signing keys are never logged. CORS permits explicit
  frontend origins and Bearer authorization with POST requests.

Routes:

```text
POST /api/auth/login
GET  /api/auth/me
GET  /api/stores/current
GET  /api/admin/users
POST /api/admin/users
```

See [HTTP contracts](api/README.md) and <http://localhost:8000/docs>.

## Environment and initial administrator

The root helper appends missing JWT settings to `python/.env`, using a random
key. It preserves existing database credentials, settings, and signing keys.
An invalid existing key causes a clear setup failure rather than silent rotation.
Root, Python, Node and frontend `.env` files stay Git-ignored. JWT settings belong
only to Python; no signing key is sent to the browser.

Exact Git Bash commands:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
./python/.venv/Scripts/python.exe scripts/setup_env.py
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps

cd python
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
python scripts/create_initial_admin.py
```

Choose your own store and administrator details at the prompts. Password entry
and confirmation are hidden; no password is accepted in command arguments or
hardcoded. If Git Bash cannot support secure input, run the final command with
`winpty python scripts/create_initial_admin.py`. Insecure echoed fallback is
refused. The CLI uses one transaction, proves the password for an existing
account, and preserves existing names/passwords. Same-input reruns are
idempotent. It refuses to promote an existing cashier or reactivate disabled
records. Attaching an existing account to a new store is restricted to this
trusted local utility with password proof; there is no public membership-edit API.

No permanent verification administrator is left behind. Initialize your own
account before using the login interface.

## React interface

- `/login`: accessible email/password/store form, validation, loading/errors,
  password visibility, and actual Axios login requests.
- `/app`: protected dashboard foundation without fabricated business statistics.
- `/app/profile`: verified user identity, role and current store.
- `/app/users`: Admin-only paginated users and cashier creation.
- `/app/status`: the existing real connectivity checks for both roles.
- `/connectivity`, `/architecture`, `/foundation`: preserved public foundation pages.

Tokens are kept only in Zustand memory. A page reload requires login again.
Protected UI verifies `/api/auth/me`; roles displayed in navigation come from
that verified identity. Expiration and HTTP 401 clear the session/private query
cache, while HTTP 403 shows access denial without logging the user out. Delayed
responses from an older session or unmounted login cannot replace a newer login.
Logout clears local state/cache only: it does not revoke a server JWT.

## Launch commands

Use separate Git Bash terminals and reuse services that are already running.

```bash
# FastAPI terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m app
```

```bash
# Express terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
npm run dev
```

```bash
# React terminal
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
npm run dev
```

Open <http://localhost:5173/login>. Stop manually launched application servers
with Ctrl+C. `docker compose down` from the root retains named data volumes;
never use the volume-removal option.

## Executed verification commands

These are the actual validation commands used on Windows (Git Bash uses `npm`
where the host PowerShell invocation used `npm.cmd`):

```bash
# From the project root
./python/.venv/Scripts/python.exe scripts/check_services.py
./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
docker compose config --quiet
docker compose ps

# From python/
./.venv/Scripts/python.exe -m pytest -q
./.venv/Scripts/python.exe -m alembic history
./.venv/Scripts/python.exe -m alembic upgrade head
./.venv/Scripts/python.exe -m alembic current
./.venv/Scripts/python.exe -m alembic check
./.venv/Scripts/python.exe scripts/verify_auth_flow.py

# From nodejs/
npm.cmd test

# From frontend/
npm.cmd test
npm.cmd run build
```

Backend tests include all Phase 1 tests plus authentication, expiry/signature,
disabled states, current roles, store isolation, duplicate emails, secure
initialization, constraints and real MySQL persistence. Fixture transactions and
savepoints roll back generated test records; no database is reset. The live
development-only verifier commits random temporary users, requests authentication
through Vite/FastAPI, verifies cashier creation/authorization and live role
changes, then removes only records created by that invocation. It prints no
passwords, hashes or JWTs.

Final results on the implemented source:

- Python: **102 passed, zero skipped**, including the original 16 Phase 1 tests.
- Frontend: **42 passed**, including all 11 Phase 1 tests and delayed-login regressions.
- Node: **8 passed**; service source and dependencies unchanged.
- React production build: **passed without warnings**.
- Alembic: `20261030_01 (head)`; **no pending upgrade operations**.
- Direct and Vite-proxied health checks: **all four services passed**.
- Live authentication verifier: **passed**, including committed account persistence,
  duplicate handling, cashier denial and fresh role checks on an existing JWT.
- Credential scan: no private environment values found in 86 checked source,
  documentation and built frontend files; runtime logs also passed.
- Verification cleanup: no permanent store, user or membership records remained.

The installed Starlette TestClient emits one existing httpx deprecation warning;
it does not fail the tests. Existing containers/volumes and Node/React processes
were preserved. The old FastAPI development process was replaced with version
0.2.0 to load the implemented endpoints for live verification.

Browser automation was unavailable (browser access host/native pipe missing).
Real HTTP integration through Vite and frontend component tests were executed;
an actual browser click-through and visual inspection were not verified.

## Limitations and next phase

There is no refresh token, persistent browser session, server-side logout
revocation, password reset, public registration, membership-edit API, OAuth,
production deployment, or production login-rate-limiting gateway. A production
deployment needs TLS, its own secrets/session policy, and deployment hardening.
No product/inventory/sales workflows, training, forecasting, POS or external
integration business logic was added. Express remains unchanged.

Recommended Phase 3: category/product/supplier management using the existing
schema, explicit Admin authorization, input validation and store isolation tests.
Phase 3 has not started.

Implementation references: [FastAPI JWT and password guidance](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/),
[PyJWT verification API](https://pyjwt.readthedocs.io/en/stable/api.html), and
[SQLAlchemy composite constraints](https://docs.sqlalchemy.org/en/20/core/constraints.html#defining-foreign-keys).

## Created and modified files

Created backend files:

```text
python/app/models/common.py
python/app/models/identity.py
python/app/models/inventory.py
python/alembic/versions/20261030_01_initial_store_aware_schema.py
python/app/core/security.py
python/app/api/dependencies.py
python/app/api/routes/auth.py
python/app/api/routes/stores.py
python/app/api/routes/admin.py
python/app/schemas/auth.py
python/app/services/auth.py
python/app/services/bootstrap.py
python/scripts/create_initial_admin.py
python/scripts/verify_auth_flow.py
python/tests/conftest.py
python/tests/auth_fixtures.py
python/tests/test_auth.py
python/tests/test_security.py
python/tests/test_schema.py
python/tests/test_bootstrap.py
```

Created frontend files:

```text
frontend/src/api/auth.js
frontend/src/api/users.js
frontend/src/store/useAuthStore.js
frontend/src/features/auth/validation.js
frontend/src/features/auth/validation.test.js
frontend/src/features/auth/SessionBoundary.jsx
frontend/src/features/auth/ProtectedRoute.jsx
frontend/src/features/auth/AuthFlow.test.jsx
frontend/src/components/FormField.jsx
frontend/src/layouts/AuthenticatedLayout.jsx
frontend/src/pages/LoginPage.jsx
frontend/src/pages/DashboardPage.jsx
frontend/src/pages/ProfilePage.jsx
frontend/src/pages/UsersPage.jsx
docs/phase-2.md
```

Modified existing files:

```text
python/app/models/__init__.py
python/alembic/env.py
python/app/core/config.py
python/app/main.py
python/.env.example
python/.env                  missing private JWT settings appended; existing values preserved
python/requirements.txt      email-validator added; installed packages preserved
scripts/setup_env.py
frontend/src/api/client.js
frontend/src/App.jsx
frontend/src/routes/AppRoutes.jsx
frontend/src/layouts/AppLayout.jsx
frontend/src/index.css
frontend/index.html
frontend/README.md
README.md
docs/api/README.md
docs/architecture/README.md
```

The only new installed Python dependency is email-validator 2.3.0 with its
dnspython 2.9.1 dependency. PyJWT and pwdlib/Argon2 were already installed. No npm
dependencies or lockfiles changed. Runtime logs/caches/build output are ignored.
