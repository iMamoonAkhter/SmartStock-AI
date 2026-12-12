# Phase 1 file inventory

Paths below are relative to `SmartStock-AI/`. Existing environments, installed
dependency folders, lockfiles, original frontend assets, and the parent
workspace's Kaggle archive were preserved.

## Created

```text
.gitignore
.env.example
docker-compose.yml
README.md
scripts/setup_env.py
scripts/check_ports.py
scripts/check_services.py
data/sample/README.md
docs/architecture/README.md
docs/api/README.md
docs/phase-1-files.md

python/.env.example
python/alembic.ini
python/alembic/env.py
python/alembic/script.py.mako
python/alembic/versions/.gitkeep
python/pytest.ini
python/app/__init__.py
python/app/__main__.py
python/app/main.py
python/app/api/__init__.py
python/app/api/routes/__init__.py
python/app/api/routes/health.py
python/app/core/__init__.py
python/app/core/config.py
python/app/core/database.py
python/app/core/redis_client.py
python/app/core/logging.py
python/app/models/__init__.py
python/app/schemas/__init__.py
python/app/schemas/health.py
python/app/workers/__init__.py
python/app/workers/celery_app.py
python/tests/test_config.py
python/tests/test_health.py
python/tests/test_integration.py

nodejs/.env.example
nodejs/src/app.js
nodejs/src/server.js
nodejs/src/config/env.js
nodejs/src/config/logger.js
nodejs/src/routes/health.js
nodejs/src/middleware/errors.js
nodejs/tests/app.test.js

frontend/.env.example
frontend/public/smartstock.svg
frontend/src/api/client.js
frontend/src/api/health.js
frontend/src/api/health.test.js
frontend/src/components/ServiceCard.jsx
frontend/src/components/StatusBadge.jsx
frontend/src/features/system/services.js
frontend/src/features/system/SystemConnectivity.jsx
frontend/src/features/system/SystemConnectivity.test.jsx
frontend/src/hooks/useSystemHealth.js
frontend/src/layouts/AppLayout.jsx
frontend/src/pages/OverviewPage.jsx
frontend/src/pages/ConnectivityPage.jsx
frontend/src/pages/ArchitecturePage.jsx
frontend/src/routes/AppRoutes.jsx
frontend/src/store/usePreferences.js
frontend/src/test/setup.js
```

Private `.env` files were generated at root and in `python/`, `nodejs/`, and
`frontend/`. They are ignored and contain local configuration; do not share them.

The requested data and future ML subdirectories exist without placeholder
business code. Build output, test caches and bytecode are ignored.

## Modified

```text
python/requirements.txt       pymysql -> pymysql[rsa]; all other entries preserved
nodejs/package.json           entrypoint, description, dev/start/test scripts
frontend/package.json         test script; dependency entries preserved
frontend/vite.config.js        Tailwind plugin, local proxy and test configuration
frontend/index.html            application title, metadata and icon
frontend/src/App.jsx           application routes
frontend/src/main.jsx          React Router and React Query providers
frontend/src/index.css         Tailwind v4 and shared styling
frontend/README.md             frontend setup and proxy instructions
```

No JavaScript source was converted to TypeScript. No business table, integration,
training pipeline, authentication module, scheduled job, or cloud deployment
was added.
