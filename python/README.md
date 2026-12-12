# SmartStock AI FastAPI backend

FastAPI owns authentication, catalog, imports, physical inventory, cash POS,
source-quality review and ML admission. Express remains an integration service.
Use the existing Python 3.13 virtual environment; do not recreate it or replace
installed dependencies. MySQL 8.4 and Redis run through the existing Docker
Compose configuration. Private environment settings and volumes are preserved.

On this Windows host, approved settings use API **18000**, React **55173**,
Node **3001**, MySQL **23306** and Redis **6379**. Portable default API/frontend
ports are Windows-reserved here. Reuse healthy listeners instead of starting
duplicate processes.

## Start development with Git Bash

Start Docker Desktop first. From the project root, reuse healthy existing
containers, or start the missing infrastructure:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
docker compose config --quiet
docker compose up -d mysql redis
docker compose ps
```

Apply reviewed migrations and start one API terminal:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m alembic current
python -m alembic upgrade head
python -m alembic check
BACKEND_PORT=18000 python -m app
```

Phase 10 head is `20261110_01`, with forty-five application tables. Startup
does not create tables. The migration adds seven reviewed-lineage tables and
extends two existing origin CHECKs; it does not rewrite old rows or columns.
Swagger is <http://localhost:18000/docs>. Database/Redis/liveness checks remain
`/api/health/database`, `/api/health/redis` and `/api/health`.

Start each missing frontend/integration server in its own terminal:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/frontend"
FASTAPI_PROXY_TARGET=http://127.0.0.1:18000 FRONTEND_PORT=55173 npm run dev
```

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/nodejs"
CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173,http://localhost:55173,http://127.0.0.1:55173" npm run dev
```

No worker is needed for source review, assessment or approval. **Only when an
ML evaluation is explicitly requested**, use the existing dedicated worker:

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI/python"
source .venv/Scripts/activate
python -m celery -A app.workers.celery_app:celery_app worker --pool=solo --concurrency=1 --queues=smartstock_ml --loglevel=INFO --without-gossip --without-mingle --without-heartbeat
```

The Windows solo worker is a development workaround, not production execution.
No Celery Beat or scheduled training is enabled. Wait for real jobs to finish
before a warm worker shutdown.

## Reviewed observed-sales workflow

1. Current-store ADMIN reviews real source identities, possible overlap and
   prior-day complete evidence in Data Quality. TEST/DEMO feeds remain TEST.
2. Declare a finite product/source scope and external historical SKU/unit
   evidence. Request an assessment; inspect every blocked/null cell and lineage.
3. A fresh eligible immutable assessment may be approved in a separate action,
   acknowledging source evidence and historical unit identity.
4. A further confirmed request evaluates explicit `reviewed_sales` dataset
   ID/hash through the existing training endpoint, queue and evaluator.
5. Review real persisted candidate metrics and immutable provenance. This new
   origin is **evaluated only**: `REVIEWED_RELEASE_UNSUPPORTED` prevents its
   release/activation/inference. Existing legacy seven-day serving is unchanged.

Phase 9's 31-day preview and `training_connected:false` remain unchanged. New
datasets tile up to 366 days into exact 31-day windows, with 20 products/sources,
50,000 facts and a 16 MiB manifest bound. Defaults retain 30 baseline/90 XGBoost
observed days and exact existing temporal/feature checks; 140 contiguous reviewed
days are preferred. Missing or closed dates are never filled with zero.
Verified zeros require explicit open-day/product evidence. Returns stay separate
from gross observed targets, and stock uncertainty never becomes latent demand.

Every new endpoint is ADMIN-only and store-scoped. Same-key retries preserve the
original intent; changed content or optimistic versions conflict. After timeout,
inspect the original persisted dataset/run rather than create a new request key.
Later source/coverage/identity changes stale an approval without rewriting it.
No HTTP field or environment option can authorize TEST-source real training.

## Verification and safe shutdown

```bash
cd "D:/WEB Dev/AI Full Stack Application Projects/SmartStock-AI"
BACKEND_PORT=18000 FRONTEND_PORT=55173 ./python/.venv/Scripts/python.exe scripts/check_services.py --via-frontend
cd python
source .venv/Scripts/activate
P10_STAMP=$(date +%Y%m%d-%H%M%S)
P10_ROOT="$(cd .. && pwd -W)"
python -m pytest -q --basetemp="$P10_ROOT/data/processed/phase10-test-temp-$P10_STAMP" -o "cache_dir=$P10_ROOT/data/processed/phase10-test-cache-$P10_STAMP"
python -m ruff check app/models/reviewed_datasets.py app/schemas/reviewed_datasets.py app/ml/reviewed_data.py app/services/reviewed_datasets.py app/api/routes/reviewed_datasets.py
```

Use fresh generated project-owned temp/cache paths; never point pytest at user
data. The phase report records actual commands/counts and distinguishes pending
checks, pre-existing warnings, global frontend lint failures and browser limits.
Do not infer test success from this command list.

Stop foreground applications with Ctrl+C in their own terminals. After jobs
finish, shut down the worker warmly. If stopping infrastructure, run
`docker compose down` from the root; keep named volumes. Never remove volumes,
prune Docker, stop unrelated listeners, delete owner TEST records or reset data.

See [full API contracts](../docs/api/README.md#phase-10-approved-reviewed-sales-datasets-and-evaluated-training),
[architecture](../docs/architecture/README.md#phase-10-explicitly-reviewed-observed-sales-evaluation),
[Phase 10 implementation/verification](../docs/phase-10.md) and
[root development instructions](../README.md).
