"""Real Phase 7 HTTP/Celery verification with strictly owned synthetic fixtures.

Credentials stay in memory. Existing store rows and public benchmark artifacts
are read only. Run with --pause-for-restart to prove persisted serving results.
"""

import argparse
import hashlib
import json
import secrets
import shutil
import sys
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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
    MLModelRelease,
    MLModelVersion,
    MLTrainingRun,
    Role,
    Store,
    StoreMembership,
    User,
)
from app.services.bootstrap import InitialAdminInput, initialize_admin
from app.services.inventory import store_zone

NEW_TABLES = {
    "ml_model_releases", "ml_model_activation_events", "ml_forecast_runs",
    "ml_forecast_points", "ml_reorder_assessments",
}
PROJECT = Path(__file__).resolve().parents[2]


def snapshot():
    """Exact hashes of all 19 pre-Phase7 application tables, including Phase6."""
    with get_session_factory()() as session:
        result = {}
        for table in Base.metadata.sorted_tables:
            if table.name in NEW_TABLES:
                continue
            rows = sorted(
                [dict(row._mapping) for row in session.execute(select(table))],
                key=lambda row: str(row.get("id", row)),
            )
            result[table.name] = {
                "count": len(rows),
                "sha256": hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest(),
            }
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-url", default="http://127.0.0.1:55173",
                        choices=["http://127.0.0.1:55173", "http://127.0.0.1:5173"])
    parser.add_argument("--pause-for-restart", action="store_true")
    options = parser.parse_args()
    if get_settings().app_env != "development" or sys.flags.optimize:
        print("Run only nonoptimized development verification.")
        return 1
    verify_auth_flow.BASE_URL = options.frontend_url
    request = verify_auth_flow.request
    nonce = uuid4().hex
    code = "P7VERIFY-" + nonce.upper()
    email, cashier_email = f"p7-admin-{nonce}@example.com", f"p7-cashier-{nonce}@example.com"
    password, cashier_password = "Aa7!" + secrets.token_urlsafe(32), "Bb8!" + secrets.token_urlsafe(32)
    source_system = "SYNTHETIC_PHASE7_" + nonce
    store_id, private_run = None, None
    user_ids, release_ids = set(), set()
    owned_ids = {name: set() for name in [
        "categories", "suppliers", "products", "stock_receipts", "stock_receipt_items",
        "inventory_batches", "stock_movements", "dataset_imports", "ml_training_runs",
        "ml_model_versions", "ml_model_releases", "ml_forecast_runs", "ml_reorder_assessments",
    ]}
    result = {"label": "SYNTHETIC Phase 7 verification, not business forecasts", "checks": []}
    evidence = PROJECT / "data/processed" / f"phase7-live-evidence-{nonce}.json"
    stage, exit_code, original_before = "original store read-only eligibility", 1, None

    def passed(label):
        result["checks"].append(label)
        print("PASS " + label, flush=True)

    def wait_for(path, token, terminal, timeout=600):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = request(path, token=token, timeout=60)
            if current["status"] in terminal:
                return current
            time.sleep(0.5)
        raise RuntimeError("Worker verification timed out.")

    try:
        original_before = snapshot()
        with get_session_factory()() as session:
            actor = session.execute(select(User.id, Store.id).join(StoreMembership, StoreMembership.user_id == User.id)
                .join(Store, Store.id == StoreMembership.store_id).where(User.is_active.is_(True),
                Store.is_active.is_(True), StoreMembership.is_active.is_(True), StoreMembership.role == Role.ADMIN,
                ~Store.code.like("%VERIFY%"), ~Store.code.like("TEST-%")).order_by(Store.id, User.id)).first()
            require_owned(actor is not None)
            original_store_id = actor[1]
            original_token = issue_access_token(actor[0], actor[1]).token
        readiness = request("/api/forecasts/eligibility", token=original_token, timeout=120)
        require_owned(not readiness["can_generate"] and readiness["active_release"] is None
                      and readiness["last_observed_date"] is None)
        require_owned(request("/api/ml/models/active", token=original_token)["active_release"] is None)
        models = request("/api/ml/models", token=original_token)
        public = [item for item in models["items"] if item["dataset_type"] == "favorita"]
        require_owned(len(public) >= 2)
        now = datetime.now(UTC).replace(microsecond=0)
        for item in public:
            detail = request(f"/api/ml/models/{item['id']}", token=original_token)
            require_owned(detail["activation_state"] == "EXPERIMENTAL_NOT_ACTIVATED")
            request(f"/api/ml/models/{item['id']}/release", token=original_token, expected=422, payload={
                "request_key": str(uuid4()), "as_of": now.isoformat(), "horizon": 7,
                "fully_observed_through": (now.date() - timedelta(days=1)).isoformat(),
                "data_fingerprint": "0" * 64, "review_acknowledged": True,
            })
        result["original_store"] = {"id": original_store_id, "status": readiness["status"],
                                    "active_release": None, "public_models_preserved": [p["id"] for p in public]}
        passed("original empty store refuses generation and public historical models refuse release")

        stage = "owned synthetic store, stock and imported daily history"
        with get_session_factory()() as session, session.begin():
            created = initialize_admin(session, InitialAdminInput(store_code=code,
                store_name="SYNTHETIC Phase 7 verification", full_name="Synthetic serving admin", email=email, password=password))
            require_owned(created.created_store and created.created_user and created.created_membership)
            store_id = created.store_id
            user_ids.add(created.user_id)
            today = datetime.now(UTC).astimezone(store_zone(session.get(Store, store_id))).date()
        cutoff = today - timedelta(days=1)
        token = request("/api/auth/login", payload={"email": email, "password": password, "store_code": code})["access_token"]
        category = request("/api/categories", token=token, expected=201, payload={"name": "SYNTHETIC Phase7 fixture"})
        supplier = request("/api/suppliers", token=token, expected=201, payload={"name": "SYNTHETIC Phase7 supplier"})
        owned_ids["categories"].add(category["id"])
        owned_ids["suppliers"].add(supplier["id"])
        products = []
        for index in range(2):
            product = request("/api/products", token=token, expected=201, payload={
                "sku": f"SYNTHETIC-P7-{index}", "name": f"SYNTHETIC Phase7 product {index}",
                "category_id": category["id"], "purchase_price": "1.00", "selling_price": "2.00", "unit": "kg",
            })
            products.append(product)
            owned_ids["products"].add(product["id"])
        receipt = request("/api/inventory/receipts", token=token, expected=201, payload={
            "supplier_id": supplier["id"], "idempotency_key": "p7-" + nonce,
            "items": [
                {"product_id": products[0]["id"], "quantity_received": "80.000", "purchase_cost": "1.00",
                 "batch_number": "SYNTHETIC-P7-EXPIRING", "expiry_date": today.isoformat()},
                {"product_id": products[0]["id"], "quantity_received": "20.000", "purchase_cost": "1.00",
                 "batch_number": "SYNTHETIC-P7-STABLE"},
            ],
        })
        owned_ids["stock_receipts"].add(receipt["id"])
        for item in receipt["items"]:
            for table, key in [("stock_receipt_items", "id"), ("inventory_batches", "batch_id"), ("stock_movements", "movement_id")]:
                owned_ids[table].add(item[key])
        rows = []
        for day in range(140):
            when = cutoff - timedelta(days=139 - day)
            for index, product in enumerate(products):
                rows.append([when.isoformat(), "SYNTHETIC-" + when.isoformat(), str(index + 1),
                             product["sku"], f"{5 + 2 * (day % 14) + 7 * index}.125", "2.00"])
        staged = upload(token, "sales", "SYNTHETIC-phase7-history.csv",
                        csv_bytes(["date", "invoice_number", "line_number", "sku", "quantity", "unit_price"], rows), source_system)
        owned_ids["dataset_imports"].add(staged["id"])
        require_owned(staged["create_rows"] == 280)
        require_owned(request(f"/api/imports/{staged['id']}/confirm", token=token, timeout=120,
                              payload={"revision": staged["revision"]})["imported_rows"] == 280)
        cashier = request("/api/admin/users", token=token, expected=201, payload={
            "full_name": "Synthetic serving cashier", "email": cashier_email, "password": cashier_password})
        user_ids.add(cashier["id"])
        cashier_token = request("/api/auth/login", payload={"email": cashier_email, "password": cashier_password,
                                                          "store_code": code})["access_token"]
        passed("140 contiguous days, two synthetic SKUs imported through Phase5; real expiring and stable stock received")

        stage = "real Phase6 Celery evaluation"
        eligible = request("/api/ml/datasets/eligibility?dataset_type=store_history", token=token, timeout=120)
        require_owned(eligible["eligibility"]["can_train"])
        training = request("/api/ml/training-runs", token=token, expected=202, payload={
            "dataset_type": "store_history", "horizon": 7, "preset": "development",
            "request_key": str(uuid4()), "data_fingerprint": eligible["fingerprint"],
        })
        private_run = training["id"]
        owned_ids["ml_training_runs"].add(private_run)
        training = wait_for(f"/api/ml/training-runs/{private_run}", token, {"COMPLETED", "FAILED"})
        require_owned(training["status"] == "COMPLETED")
        version_id = training["model_version_id"]
        owned_ids["ml_model_versions"].add(version_id)
        model = request(f"/api/ml/models/{version_id}", token=token)
        metrics = request(f"/api/ml/training-runs/{private_run}/metrics", token=token)
        result["evaluation"] = {"run": training, "model": model, "metrics": metrics}
        business_before = snapshot()
        passed("genuine Phase6 Celery evaluation completed; validation selected candidate frozen")

        stage = "real Celery full-history release refit"
        release_intent = {"request_key": str(uuid4()), "as_of": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "fully_observed_through": cutoff.isoformat(), "horizon": 7,
            "data_fingerprint": eligible["fingerprint"], "review_acknowledged": True}
        release = request(f"/api/ml/models/{version_id}/release", token=token, expected=202, payload=release_intent)
        release_ids.add(release["id"])
        owned_ids["ml_model_releases"].add(release["id"])
        release = wait_for(f"/api/ml/releases/{release['id']}", token, {"READY", "FAILED"})
        result["release"] = release
        if release["status"] != "READY":
            print("Release safe summary:", release.get("error_summary"), flush=True)
        require_owned(release["status"] == "READY")
        require_owned(release["training_cutoff"] == cutoff.isoformat() and release["selected_candidate"] == model["selected_candidate"])
        with get_session_factory()() as session:
            row = session.get(MLModelRelease, release["id"])
            release_path = (paths(get_settings())[2] / row.artifact_reference).resolve()
            manifest = json.loads(release_path.read_bytes())
            require_owned(hashlib.sha256(release_path.read_bytes()).hexdigest() == row.artifact_checksum)
            require_owned(manifest["cutoff"] == cutoff.isoformat() and manifest["source_run_id"] == private_run)
            require_owned(manifest["history_qa"]["observations"] == 280
                          and all(p["observations"] == 140 for p in manifest["history_qa"]["per_product"]))
            if release["selected_candidate"] == "xgboost":
                require_owned(manifest["training_feature_rows"] == 224
                              and set(manifest["training_feature_rows_by_series"].values()) == {112}
                              and manifest["model_sha256"] != model["model_checksum"])
                require_owned(hashlib.sha256((paths(get_settings())[2] / manifest["model_ref"]).read_bytes()).hexdigest()
                              == manifest["model_sha256"])
            else:
                require_owned(manifest["format"] == "baseline-json" and manifest["model_ref"] is None
                              and not (release_path.parent / "model.json").exists())
            result["release_manifest"] = manifest
        require_owned(request(f"/api/ml/models/{version_id}/release", token=token,
                              payload=release_intent)["id"] == release["id"])
        require_owned(snapshot() == business_before)
        passed("real Celery immutable deployment refit READY through yesterday, source artifacts and 19 old tables unchanged")

        stage = "explicit audited activation and seven-day recursive HTTP forecast"
        action = {"request_key": str(uuid4()), "reason": "SYNTHETIC reviewed Phase7 live verification", "review_acknowledged": True}
        activated = request(f"/api/ml/releases/{release['id']}/activate", token=token, payload=action)
        require_owned(activated["status"] == "ACTIVE")
        require_owned(request(f"/api/ml/releases/{release['id']}/activate", token=token, payload=action) == activated)
        request(f"/api/ml/releases/{release['id']}/activate", token=token, expected=409,
                payload=action | {"reason": "Different synthetic intent"})
        deactivation = {"request_key": str(uuid4()), "reason": "SYNTHETIC explicit deactivation review"}
        require_owned(request(f"/api/ml/releases/{release['id']}/deactivate", token=token,
                              payload=deactivation)["status"] == "INACTIVE")
        require_owned(request("/api/ml/models/active", token=token)["active_release"] is None)
        require_owned(request(f"/api/ml/releases/{release['id']}/activate", token=token,
                              payload=action | {"request_key": str(uuid4())})["status"] == "ACTIVE")
        forecast_intent = {"request_key": str(uuid4()), "release_id": release["id"], "horizon": 7,
            "as_of": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "fully_observed_through": cutoff.isoformat(), "data_fingerprint": eligible["fingerprint"]}
        forecast = request("/api/forecasts/generate", token=token, expected=201, payload=forecast_intent, timeout=120)
        owned_ids["ml_forecast_runs"].add(forecast["id"])
        points = request(f"/api/forecasts/{forecast['id']}/points?page_size=100", token=token)
        require_owned(points["total"] == 14 and len(points["items"]) == 14)
        require_owned({p["forecast_date"] for p in points["items"]} == {(today + timedelta(days=i)).isoformat() for i in range(7)})
        require_owned(all(Decimal(p["predicted_quantity"]) >= 0 and len(p["predicted_quantity"].split(".")[1]) == 3 for p in points["items"]))
        require_owned(request("/api/forecasts/generate", token=token, payload=forecast_intent) == forecast)
        request("/api/forecasts/generate", token=token, expected=409, payload=forecast_intent | {"data_fingerprint": "0" * 64})
        for horizon in (14, 30):
            request("/api/forecasts/generate", token=token, expected=422,
                    payload=forecast_intent | {"request_key": str(uuid4()), "horizon": horizon})
        result["forecast"], result["points"] = forecast, points
        passed("explicit activation audit/replay, 14 Decimal points on seven full dates, idempotent forecast and rejected 14/30 days")

        stage = "conservative expiry-aware reorder assessments"
        def assess(product_id, **assumptions):
            intent = {"request_key": str(uuid4()), "forecast_id": forecast["id"], "product_id": product_id, **assumptions}
            record = request("/api/reorder/assessments", token=token, expected=201, payload=intent)
            owned_ids["ml_reorder_assessments"].add(record["id"])
            require_owned(request("/api/reorder/assessments", token=token, payload=intent) == record)
            return record
        missing = assess(products[0]["id"])
        assumptions = {"lead_time_days": 2, "review_period_days": 3, "safety_stock": "1.250",
                       "unit_step": "0.125", "full_day_planning_acknowledged": True}
        unknown_stock = assess(products[1]["id"], **assumptions)
        provisional = assess(products[0]["id"], **assumptions)
        require_owned(missing["suggested_quantity"] is None and missing["status"] == "INSUFFICIENT_INPUTS")
        require_owned(unknown_stock["suggested_quantity"] is None and unknown_stock["status"] == "UNINITIALIZED_STOCK")
        require_owned(provisional["status"] == "PROVISIONAL_MANUAL_REVIEW" and Decimal(provisional["projected_expiry_loss"]) > 0)
        require_owned(Decimal(provisional["suggested_quantity"]) % Decimal("0.125") == 0)
        require_owned(request(f"/api/inventory/products/{products[0]['id']}/stock", token=token)["on_hand_stock"] == "100.000")
        require_owned(snapshot() == business_before)
        result["assessments"] = [missing, unknown_stock, provisional]
        result["old_19_tables_unchanged_during_serving"] = True
        passed("unknown assumptions/stock refuse quantities; real FEFO expiry and Decimal step produce provisional review without stock writes")

        stage = "role and cross-store isolation"
        for path in ["/api/ml/models/active", "/api/ml/releases", "/api/forecasts/eligibility", "/api/forecasts", "/api/reorder/assessments"]:
            request(path, token=cashier_token, expected=403)
        for path, payload in [
            ("/api/forecasts/generate", forecast_intent),
            (f"/api/ml/models/{version_id}/release", release_intent),
            (f"/api/ml/releases/{release['id']}/activate", action),
            (f"/api/ml/releases/{release['id']}/deactivate", action),
            ("/api/reorder/assessments", {"request_key": str(uuid4()), "forecast_id": forecast["id"], "product_id": products[0]["id"]}),
        ]:
            request(path, token=cashier_token, expected=403, payload=payload)
        for path in [f"/api/ml/releases/{release['id']}", f"/api/forecasts/{forecast['id']}",
                     f"/api/forecasts/{forecast['id']}/points", f"/api/reorder/assessments/{provisional['id']}"]:
            request(path, token=original_token, expected=404)
        passed("CASHIER forbidden on serving reads/writes; foreign-store records return 404")

        stage = "restart persistence"
        if options.pause_for_restart:
            print("RESTART_READY: restart only project FastAPI and Celery; then send Enter.", flush=True)
            require_owned(bool(sys.stdin.readline()))
        require_owned(request(f"/api/forecasts/{forecast['id']}", token=token) == forecast)
        require_owned(request(f"/api/forecasts/{forecast['id']}/points?page_size=100", token=token) == points)
        require_owned(request("/api/forecasts/generate", token=token, payload=forecast_intent) == forecast)
        require_owned(request(f"/api/reorder/assessments/{provisional['id']}", token=token) == provisional)
        require_owned(snapshot() == business_before)
        result["restart_checked"] = options.pause_for_restart
        passed("persisted forecast/points/reorder and immutable replay survive project API/worker restart" if options.pause_for_restart
               else "persisted forecast/points/reorder readback; restart was not requested")
        exit_code = 0
    except Exception as error:  # noqa: BLE001 - never print credentials or HTTP bodies
        result["failure"] = {"stage": stage, "error_type": type(error).__name__}
        print(f"FAIL Phase7 at {stage} ({type(error).__name__}); sensitive details suppressed.", file=sys.stderr, flush=True)
    finally:
        if store_id is not None:
            try:
                artifact_directories = []
                with get_session_factory()() as session, session.begin():
                    store = session.get(Store, store_id)
                    require_owned(store is not None and store.code == code and store.name == "SYNTHETIC Phase 7 verification")
                    users = session.scalars(select(User).where(User.id.in_(user_ids))).all()
                    require_owned(len(users) == len(user_ids) and {u.email for u in users} <= {email, cashier_email})
                    require_owned(not session.scalars(select(StoreMembership).where(StoreMembership.user_id.in_(user_ids), StoreMembership.store_id != store_id)).all())
                    require_owned(all(m.user_id in user_ids for m in session.scalars(select(StoreMembership).where(StoreMembership.store_id == store_id))))
                    runs = session.scalars(select(MLTrainingRun).where(MLTrainingRun.store_id == store_id)).all()
                    require_owned({r.id for r in runs} == owned_ids["ml_training_runs"])
                    require_owned(all(r.status in {"COMPLETED", "FAILED"} and r.dataset_type == "store_history" and r.created_by_user_id in user_ids for r in runs))
                    versions = session.scalars(select(MLModelVersion).where(MLModelVersion.store_id == store_id)).all()
                    require_owned({v.id for v in versions} == owned_ids["ml_model_versions"])
                    releases = session.scalars(select(MLModelRelease).where(MLModelRelease.store_id == store_id)).all()
                    require_owned({r.id for r in releases} == release_ids and all(r.source_run_id == private_run and r.status not in {"QUEUED", "REFITTING"} for r in releases))
                    artifact_root = paths(get_settings())[2].resolve()
                    for row, relative, identity in [
                        *[(v, Path("stores") / str(store_id) / str(v.training_run_id), ("run_id", str(v.training_run_id))) for v in versions],
                        *[(r, Path("releases/stores") / str(store_id) / str(r.id), ("release_id", str(r.id))) for r in releases],
                    ]:
                        directory = (artifact_root / relative).resolve()
                        require_owned(PROJECT.resolve() in directory.parents and artifact_root in directory.parents)
                        if not directory.exists():
                            require_owned(not row.artifact_reference)
                            continue
                        manifest_path = directory / "manifest.json"
                        require_owned(row.artifact_reference and manifest_path == (artifact_root / row.artifact_reference).resolve())
                        require_owned(hashlib.sha256(manifest_path.read_bytes()).hexdigest() == row.artifact_checksum)
                        manifest = json.loads(manifest_path.read_bytes())
                        require_owned(manifest["store_id"] == store_id and str(manifest[identity[0]]) == identity[1])
                        require_owned(all(p.is_file() and p.name in {"model.json", "source.json", "manifest.json"} for p in directory.iterdir()))
                        artifact_directories.append(directory)
                    tables = [t for t in reversed(Base.metadata.sorted_tables) if "store_id" in t.c]
                    for table in tables:
                        rows = list(session.execute(select(table).where(table.c.store_id == store_id)).mappings())
                        actual = {r["id"] for r in rows} if "id" in table.c else set()
                        if table.name in owned_ids:
                            require_owned(actual == owned_ids[table.name])
                        elif table.name in {"stock_adjustments", "import_column_mappings", "dataset_import_errors"}:
                            require_owned(not rows)
                        elif table.name not in {"store_memberships", "historical_sales", "dataset_import_rows", "ml_evaluation_results",
                                                "ml_model_activation_events", "ml_forecast_points"}:
                            raise RuntimeError("Unexpected table requires manual ownership review.")
                        if table.name in {"historical_sales", "dataset_import_rows", "dataset_import_errors"}:
                            require_owned(all(r["dataset_import_id"] in owned_ids["dataset_imports"] for r in rows))
                        if table.name == "ml_evaluation_results":
                            require_owned(all(r["training_run_id"] == private_run for r in rows))
                        if table.name == "ml_model_activation_events":
                            require_owned(all(r["release_id"] in release_ids and r["actor_user_id"] in user_ids for r in rows))
                        if table.name == "ml_forecast_points":
                            require_owned(all(r["forecast_id"] in owned_ids["ml_forecast_runs"] and r["product_id"] in owned_ids["products"] for r in rows))
                    require_owned(all(r.source_system == source_system and r.created_by_user_id in user_ids
                                      for r in session.scalars(select(DatasetImport).where(DatasetImport.store_id == store_id))))
                    # All ownership proofs complete before the first delete.
                    for table in tables:
                        session.execute(delete(table).where(table.c.store_id == store_id))
                    session.execute(delete(User).where(User.id.in_(user_ids), User.email.in_([email, cashier_email])))
                    session.execute(delete(Store).where(Store.id == store_id, Store.code == code))
                for directory in artifact_directories:
                    shutil.rmtree(directory)
                result["cleanup"] = "UUID-owned store rows and verified private artifact directories removed"
                print("Cleaned only this invocation's UUID-owned synthetic rows and verified private artifacts.", flush=True)
            except Exception as error:  # noqa: BLE001 - retain uncertain fixtures
                result["cleanup"] = "INCOMPLETE: retained uncertain fixture; " + type(error).__name__
                print("Cleanup ownership verification failed; uncertain fixtures retained.", file=sys.stderr, flush=True)
                exit_code = 1
        if original_before is not None:
            result["final_original_19_tables_match"] = snapshot() == original_before
            if not result["final_original_19_tables_match"]:
                exit_code = 1
        result["success"] = exit_code == 0
        atomic_json(evidence, result)
        print("Evidence:", evidence.name, flush=True)
        close_database()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
