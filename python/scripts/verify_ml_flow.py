"""Development-only real HTTP/Redis/Celery verification with owned synthetic data.

Public benchmark results remain available to an existing administrator. This
trusted local operator utility issues an in-memory token for that read-only
benchmark scope; it never resets credentials or changes existing identities.
Synthetic store fixtures are explicitly labelled and removed only after strict
ownership checks. Use --pause-for-restart to restart API/worker between jobs.
"""

import argparse
import hashlib
import json
import secrets
import shutil
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verify_auth_flow
from sqlalchemy import delete, select
from verify_import_flow import csv_bytes, upload
from verify_inventory_flow import require_owned

from app.core.config import get_settings
from app.core.database import Base, close_database, get_session_factory
from app.core.security import issue_access_token
from app.ml.data import atomic_json, paths
from app.models import (
    DatasetImport,
    MLEvaluationResult,
    MLModelVersion,
    MLTrainingRun,
    Role,
    Store,
    StoreMembership,
    User,
)
from app.services.bootstrap import InitialAdminInput, initialize_admin


def operational_snapshot():
    """Hash exact rows, including Decimal values; exclude all new ML tables."""
    with get_session_factory()() as session:
        result = {}
        for table in Base.metadata.sorted_tables:
            if table.name.startswith('ml_'):
                continue
            rows = sorted([dict(row._mapping) for row in session.execute(select(table))], key=lambda row: str(row.get('id', row)))
            result[table.name] = hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frontend-url', default='http://127.0.0.1:55173', choices=['http://127.0.0.1:55173', 'http://127.0.0.1:5173'])
    parser.add_argument('--pause-for-restart', action='store_true')
    args = parser.parse_args()
    if get_settings().app_env != 'development' or sys.flags.optimize:
        print('Run only nonoptimized development verification.')
        return 1
    verify_auth_flow.BASE_URL = args.frontend_url
    request = verify_auth_flow.request
    nonce = uuid4().hex
    code = 'P6VERIFY-' + nonce.upper()
    email = f'p6-admin-{nonce}@example.com'
    cashier_email = f'p6-cashier-{nonce}@example.com'
    password = 'Aa7!' + secrets.token_urlsafe(32)
    cashier_password = 'Bb8!' + secrets.token_urlsafe(32)
    source = 'SYNTHETIC_PHASE6_' + nonce
    store_id = None
    user_ids = set()
    private_runs = set()
    owned_ids = {name: set() for name in ['categories', 'suppliers', 'products', 'stock_receipts', 'stock_receipt_items', 'inventory_batches', 'stock_movements', 'dataset_imports']}
    result = {'label': 'PHASE 6 LIVE VERIFICATION; private results are SYNTHETIC TEST FIXTURES', 'public_runs': []}
    stage = 'existing administrator and empty store eligibility'
    exit_code = 1

    def queue(token, kind):
        eligible = request('/api/ml/datasets/eligibility?dataset_type=' + kind, token=token, timeout=120)
        require_owned(eligible['eligibility']['can_train'])
        intent = {'dataset_type': kind, 'horizon': 7, 'preset': 'development', 'request_key': str(uuid4()), 'data_fingerprint': eligible['fingerprint']}
        started = time.perf_counter()
        queued = request('/api/ml/training-runs', token=token, payload=intent, expected=202, timeout=30)
        elapsed = time.perf_counter() - started
        require_owned(queued['status'] == 'QUEUED' and queued['task_id'])
        if kind == 'store_history':
            private_runs.add(queued['id'])
        print(f"QUEUED {kind} run={queued['id']} task={queued['task_id']} HTTP_seconds={elapsed:.3f}", flush=True)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            current = request(f"/api/ml/training-runs/{queued['id']}", token=token)
            if current['status'] in {'COMPLETED', 'FAILED'}:
                break
            time.sleep(0.5)
        require_owned(current['status'] == 'COMPLETED')
        stages = [event['stage'] for event in current['stage_history']]
        require_owned(stages == ['QUEUED', 'VALIDATING', 'PREPROCESSING', 'TRAINING', 'EVALUATING', 'SAVING', 'COMPLETED'])
        replay = request('/api/ml/training-runs', token=token, payload=intent)
        require_owned(replay['id'] == current['id'] and replay['status'] == 'COMPLETED')
        metrics = request(f"/api/ml/training-runs/{current['id']}/metrics", token=token)
        evaluation = request(f"/api/ml/training-runs/{current['id']}/evaluation?page_size=100", token=token)
        model = request(f"/api/ml/models/{current['model_version_id']}", token=token)
        require_owned(set(metrics['metrics']['test']) == {'last_observed', 'moving_average_7', 'seasonal_naive_7', 'xgboost'})
        require_owned(evaluation['total'] > 0 and model['activation_state'] == 'EXPERIMENTAL_NOT_ACTIVATED')
        artifact_root = paths(get_settings())[2].resolve()
        manifest = (artifact_root / model['artifact_reference']).resolve()
        native = (artifact_root / model['model_reference']).resolve()
        require_owned(artifact_root in manifest.parents and artifact_root in native.parents)
        require_owned(hashlib.sha256(manifest.read_bytes()).hexdigest() == model['artifact_checksum'])
        require_owned(hashlib.sha256(native.read_bytes()).hexdigest() == model['model_checksum'])
        print(f"PASS Celery {kind}: completed stages, native JSON/checksums, metrics, bounded comparisons and idempotent replay.", flush=True)
        return {'run': current, 'metrics': metrics, 'model': model, 'comparison_count': evaluation['total'], 'queue_http_seconds': elapsed}

    try:
        with get_session_factory()() as session:
            actor = session.execute(select(User.id, Store.id).join(StoreMembership, StoreMembership.user_id == User.id).join(Store, Store.id == StoreMembership.store_id).where(User.is_active.is_(True), Store.is_active.is_(True), StoreMembership.is_active.is_(True), StoreMembership.role == Role.ADMIN, ~Store.code.like('P6VERIFY-%')).order_by(Store.id, User.id)).first()
            require_owned(actor is not None)
            public_token = issue_access_token(actor[0], actor[1]).token
        original_before = operational_snapshot()
        existing = request('/api/ml/datasets/eligibility?dataset_type=store_history', token=public_token, timeout=120)
        result['existing_store_eligibility'] = existing
        if existing['quality']['row_count'] == 0:
            require_owned(not existing['eligibility']['can_train'])
        stage = 'real public Favorita job'
        public = queue(public_token, 'favorita')
        require_owned(operational_snapshot() == original_before)
        result['public_runs'].append(public)
        print('PASS original operational data unchanged by public benchmark training.', flush=True)

        stage = 'isolated synthetic store setup and real login'
        with get_session_factory()() as session, session.begin():
            created = initialize_admin(session, InitialAdminInput(store_code=code, store_name='SYNTHETIC Phase 6 verification', full_name='Synthetic ML admin', email=email, password=password))
            require_owned(created.created_store and created.created_user and created.created_membership)
            store_id = created.store_id
            user_ids.add(created.user_id)
        token = request('/api/auth/login', payload={'email': email, 'password': password, 'store_code': code})['access_token']
        category = request('/api/categories', token=token, expected=201, payload={'name': 'SYNTHETIC ML fixture'})
        owned_ids['categories'].add(category['id'])
        supplier = request('/api/suppliers', token=token, expected=201, payload={'name': 'SYNTHETIC ML supplier'})
        owned_ids['suppliers'].add(supplier['id'])
        products = []
        for index in range(2):
            product = request('/api/products', token=token, expected=201, payload={'sku': f'SYNTHETIC-P6-{index}', 'name': f'SYNTHETIC fixture product {index}', 'category_id': category['id'], 'purchase_price': '1.00', 'selling_price': '2.00'})
            products.append(product)
            owned_ids['products'].add(product['id'])
        receipt = request('/api/inventory/receipts', token=token, expected=201, payload={'supplier_id': supplier['id'], 'idempotency_key': 'p6-' + nonce, 'items': [{'product_id': products[0]['id'], 'quantity_received': '20.000', 'purchase_cost': '1.00', 'batch_number': 'SYNTHETIC-P6'}]})
        owned_ids.update(categories={category['id']}, suppliers={supplier['id']}, products={p['id'] for p in products}, stock_receipts={receipt['id']}, stock_receipt_items={x['id'] for x in receipt['items']}, inventory_batches={x['batch_id'] for x in receipt['items']}, stock_movements={x['movement_id'] for x in receipt['items']})
        headers = ['date', 'invoice_number', 'line_number', 'sku', 'quantity', 'unit_price']
        rows = []
        for day in range(140):
            when = date(2025, 1, 1) + timedelta(days=day)
            for index, product in enumerate(products):
                quantity = f'{10 + index * 4 + when.weekday() * 2 + day % 3}.125'
                rows.append([when.isoformat(), 'SYNTHETIC-' + when.isoformat(), str(index + 1), product['sku'], quantity, '2.00'])
        staged = upload(token, 'sales', 'SYNTHETIC-training-history.csv', csv_bytes(headers, rows), source)
        owned_ids['dataset_imports'] = {staged['id']}
        request(f"/api/imports/{staged['id']}/confirm", token=token, payload={'revision': staged['revision']})
        cashier = request('/api/admin/users', token=token, expected=201, payload={'full_name': 'Synthetic ML cashier', 'email': cashier_email, 'password': cashier_password})
        user_ids.add(cashier['id'])
        cashier_token = request('/api/auth/login', payload={'email': cashier_email, 'password': cashier_password, 'store_code': code})['access_token']
        request('/api/ml/datasets', token=cashier_token, expected=403)
        request('/api/ml/training-runs', token=cashier_token, expected=403, payload={'dataset_type': 'store_history', 'horizon': 7, 'preset': 'development', 'request_key': str(uuid4()), 'data_fingerprint': '0' * 64})
        request(f"/api/ml/training-runs/{public['run']['id']}", token=token, expected=404)
        request(f"/api/ml/models/{public['model']['id']}", token=token, expected=404)
        stage = 'real synthetic store-history worker job and read-only verification'
        before = operational_snapshot()
        synthetic = queue(token, 'store_history')
        require_owned(operational_snapshot() == before)
        result['synthetic_store_run'] = synthetic
        result['read_only_operational_hashes_match'] = True
        request(f"/api/ml/training-runs/{synthetic['run']['id']}", token=public_token, expected=404)
        print('PASS synthetic Decimal history, store isolation, CASHIER rejection and exact unchanged operational rows/20.000 stock.', flush=True)

        stage = 'restart persistence and a second real public worker task'
        if args.pause_for_restart:
            print('RESTART_READY: restart only this project FastAPI and Celery worker, then send Enter.', flush=True)
            require_owned(bool(sys.stdin.readline()))
        require_owned(request(f"/api/ml/training-runs/{public['run']['id']}", token=public_token)['status'] == 'COMPLETED')
        result['public_runs'].append(queue(public_token, 'favorita'))
        require_owned(operational_snapshot() == before)
        result['restart_checked'] = args.pause_for_restart
        evidence = Path(__file__).resolve().parents[2] / 'data/processed' / f'phase6-live-evidence-{nonce}.json'
        atomic_json(evidence, result)
        print('PASS repeat queued task and persisted results; evidence:', evidence.name, flush=True)
        exit_code = 0
    except Exception:  # noqa: BLE001 - never print credentials or raw HTTP bodies
        print(f'FAIL Phase 6 live verification at {stage}; sensitive details suppressed.', file=sys.stderr, flush=True)
    finally:
        if store_id is not None:
            try:
                artifact_directories = []
                with get_session_factory()() as session, session.begin():
                    store = session.get(Store, store_id)
                    require_owned(store is not None and store.code == code and store.name == 'SYNTHETIC Phase 6 verification')
                    users = session.scalars(select(User).where(User.id.in_(user_ids))).all()
                    require_owned({user.email for user in users}.issubset({email, cashier_email}) and len(users) == len(user_ids))
                    require_owned(not session.scalars(select(StoreMembership).where(StoreMembership.user_id.in_(user_ids), StoreMembership.store_id != store_id)).all())
                    require_owned(all(m.user_id in user_ids for m in session.scalars(select(StoreMembership).where(StoreMembership.store_id == store_id))))
                    runs = session.scalars(select(MLTrainingRun).where(MLTrainingRun.store_id == store_id)).all()
                    require_owned({r.id for r in runs} == private_runs and all(r.status in {'COMPLETED', 'FAILED'} and r.created_by_user_id in user_ids and r.dataset_type == 'store_history' for r in runs))
                    versions = session.scalars(select(MLModelVersion).where(MLModelVersion.store_id == store_id)).all()
                    require_owned(all(v.training_run_id in private_runs for v in versions))
                    operational_tables = [table for table in reversed(Base.metadata.sorted_tables) if not table.name.startswith('ml_') and 'store_id' in table.c]
                    for table in operational_tables:
                        actual = set(session.scalars(select(table.c.id).where(table.c.store_id == store_id))) if 'id' in table.c else set()
                        if table.name in owned_ids:
                            require_owned(actual == owned_ids[table.name])
                        elif table.name in {'stock_adjustments', 'import_column_mappings', 'dataset_import_errors'}:
                            require_owned(not actual)
                        elif table.name not in {'store_memberships', 'historical_sales', 'dataset_import_rows'}:
                            raise RuntimeError('An unexpected owned table requires manual cleanup review.')
                        if table.name in {'historical_sales', 'dataset_import_rows', 'dataset_import_errors'}:
                            require_owned(all(r in owned_ids['dataset_imports'] for r in session.scalars(select(table.c.dataset_import_id).where(table.c.store_id == store_id))))
                    require_owned(all(row.source_system == source and row.created_by_user_id in user_ids for row in session.scalars(select(DatasetImport).where(DatasetImport.store_id == store_id))))
                    # Remove only precisely owned new artifact namespaces, after resolving containment.
                    artifact_root = paths(get_settings())[2].resolve()
                    project_root = Path(__file__).resolve().parents[2].resolve()
                    for version in versions:
                        directory = (artifact_root / 'stores' / str(store_id) / str(version.training_run_id)).resolve()
                        require_owned(project_root in directory.parents and artifact_root in directory.parents and directory.parent == (artifact_root / 'stores' / str(store_id)).resolve())
                        manifest_path = directory / 'manifest.json'
                        require_owned(hashlib.sha256(manifest_path.read_bytes()).hexdigest() == version.artifact_checksum)
                        manifest = json.loads(manifest_path.read_bytes())
                        require_owned(manifest['store_id'] == store_id and manifest['run_id'] == str(version.training_run_id))
                        require_owned({p.name for p in directory.iterdir()} <= {'model.json', 'manifest.json'})
                        artifact_directories.append(directory)
                    for model in [MLEvaluationResult, MLModelVersion, MLTrainingRun]:
                        session.execute(delete(model).where(model.store_id == store_id))
                    for table in operational_tables:
                        session.execute(delete(table).where(table.c.store_id == store_id))
                    session.execute(delete(User).where(User.id.in_(user_ids), User.email.in_([email, cashier_email])))
                    session.execute(delete(Store).where(Store.id == store_id, Store.code == code))
                for directory in artifact_directories:
                    shutil.rmtree(directory)
                print('Cleaned only UUID-owned synthetic ML/import/inventory fixtures. Public benchmark models remain persisted.', flush=True)
            except Exception:  # noqa: BLE001 - preserve uncertain fixtures without leaking identities
                print('Safe cleanup stopped; preserve and inspect this run\'s P6VERIFY store.', file=sys.stderr, flush=True)
                exit_code = 1
        close_database()
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
