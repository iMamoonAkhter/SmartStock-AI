"""Development-only real-proxy Phase 10 verification with exact fixture cleanup.

All sources and evidence are explicitly SYNTHETIC/TEST. An isolated in-process
pure-assembler engineering harness exercises approval persistence without
changing source classifications or adding any HTTP/environment bypass. The
unpatched production API must refuse training that very same approved fixture.
The optional real-Celery refusal probe creates one captured synthetic run that
must fail before fitting; no model registration or release is created.
"""

import argparse
import csv
import hashlib
import io
import json
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Lock
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.database import Base, close_database, get_session_factory
from app.core.redis_client import get_redis_client
from app.ml import reviewed_data
from app.ml.data import (
    Dataset,
    _dates,
    assess_eligibility,
    atomic_json,
    audit_observations,
    checksum,
    paths,
)
from app.ml.features import FEATURE_NAMES
from app.ml.pipeline import (
    _versions,
    load_native_artifact,
    run_experiment,
    save_artifact,
    validated_config,
)
from app.models import MLModelRelease, MLTrainingRun, Store, StoreMembership, User
from app.models.data_quality import SalesSource
from app.models.reviewed_datasets import ReviewedDataset as DatasetRecord
from app.models.reviewed_datasets import (
    ReviewedDatasetBlock,
    ReviewedDatasetEvent,
    ReviewedDatasetWriteIntent,
)
from app.schemas.ml import TrainingRequest
from app.schemas.reviewed_datasets import DatasetApproval, DatasetAssessment
from app.services import ml, reviewed_datasets
from app.services.auth import AuthContext
from app.services.bootstrap import InitialAdminInput, initialize_admin
from app.services.inventory import store_zone

PROJECT = Path(__file__).resolve().parents[2]
QUALITY = "/api/data-quality"
PREFIX = "/api/ml/reviewed-datasets"
QUALITY_TABLES = frozenset({
    "sales_source_registry", "sales_source_events", "sales_day_coverage",
    "sales_day_coverage_events", "sales_overlap_cases", "sales_overlap_resolutions",
    "sales_training_preview_snapshots", "sales_quality_write_intents",
})
NEW_TABLES = frozenset(name for name in Base.metadata.tables if name.startswith("ml_reviewed_"))


def require(condition):
    if not condition:
        raise RuntimeError("Synthetic verification or exact fixture ownership proof failed.")


def exact_receipt_overlap(cases, sale):
    """Select the one native sale/item pair; classification is asserted later.

    An imported receipt creates possible pairs with every same-product/day POS
    item. Invoice equality alone does not identify its native POS counterpart,
    and candidate hash ordering is deliberately irrelevant to this verifier.
    """
    matches = [case for case in cases
        if case["imported"]["invoice_number"] == sale["receipt_number"]
        and case["pos"]["sale_id"] == sale["id"]
        and case["pos"]["item_id"] == sale["items"][0]["id"]]
    require(len(matches) == 1)
    return matches[0]


def capture_fixture_ids(session, stores, expected):
    """Read exact current IDs only inside the already identified UUID stores.

    HTTP failure does not prove a write was rolled back. Cleanup recaptures
    under the same Store locks before its independent ownership proofs, never
    replaying an uncertain mutation or accepting disappearance of prior IDs.
    """
    for name, table in Base.metadata.tables.items():
        if "store_id" in table.c:
            identifiers = set(session.scalars(select(table.c.id).where(table.c.store_id.in_(stores))))
            require(expected[name] <= identifiers)
            expected[name] = identifiers


def snapshot(*, exclude_stores=(), exclude_users=(), only_stores=(), operational=False):
    """Hash complete prior facts; raw rows and sensitive columns never leave memory."""
    result = {}
    with get_session_factory()() as session:
        for name, table in Base.metadata.tables.items():
            if name in NEW_TABLES or (operational and name in QUALITY_TABLES):
                continue
            query = select(table)
            if "store_id" in table.c:
                if only_stores:
                    query = query.where(table.c.store_id.in_(only_stores))
                elif exclude_stores:
                    query = query.where(table.c.store_id.not_in(exclude_stores))
            elif name == "stores":
                if only_stores:
                    query = query.where(table.c.id.in_(only_stores))
                elif exclude_stores:
                    query = query.where(table.c.id.not_in(exclude_stores))
            elif name == "users":
                if only_stores:
                    query = query.where(table.c.id.in_(select(StoreMembership.user_id).where(StoreMembership.store_id.in_(only_stores))))
                elif exclude_users:
                    query = query.where(table.c.id.not_in(exclude_users))
            rows = sorted([dict(row._mapping) for row in session.execute(query)], key=lambda row: str(row.get("id", row)))
            result[name] = {"count": len(rows), "sha256": hashlib.sha256(json.dumps(rows, default=str, sort_keys=True).encode()).hexdigest()}
    require(len(result) == (30 if operational else 38))
    return result


def protected_files():
    """Checksum private config, the original archive and existing artifacts only."""
    settings = get_settings()
    archive, _, artifact_root = paths(settings)
    files = [PROJECT / path for path in (".env", "python/.env", "nodejs/.env", "frontend/.env")]
    files += [archive]
    if artifact_root.exists():
        files.extend(path for path in artifact_root.rglob("*") if path.is_file())
    result = {}
    for path in files:
        if path.is_file():
            require(not path.is_symlink() and not path.is_junction())
            result[str(path.absolute())] = (path.stat().st_size, checksum(path))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-url", default="http://127.0.0.1:55173", choices=["http://127.0.0.1:55173"])
    parser.add_argument("--pause-for-restart", action="store_true")
    parser.add_argument("--verify-celery-refusal", action="store_true",
                        help="Use an already running owned real worker to refuse one captured SYNTHETIC task before fitting.")
    options = parser.parse_args()
    if get_settings().app_env != "development" or sys.flags.optimize:
        print("Run only nonoptimized development verification.")
        return 1
    nonce = uuid4().hex
    marker = "SYNTHETIC Phase10 " + nonce
    codes = [f"P10VERIFY-{letter}-{nonce.upper()}" for letter in ("A", "B")]
    emails = [f"p10-{role}-{nonce}@example.com" for role in ("admin", "cashier")]
    passwords = ["Aa7!" + secrets.token_urlsafe(32) for _ in emails]
    stores, users = {}, set()
    expected = {name: set() for name in Base.metadata.tables}
    memory_lock = Lock()
    original, protected = snapshot(), protected_files()
    result = {"label": "SYNTHETIC ENGINEERING FIXTURE ONLY; not genuine retail evidence or an operational model", "checks": []}
    evidence = PROJECT / "data/processed" / f"phase10-live-evidence-{nonce}.json"
    artifact_root = PROJECT / "data/processed" / f"phase10-synthetic-artifacts-{nonce}"
    artifact_files = {}
    refusal_run = None
    refusal_acked = False
    stage, outcome = "UUID-owned fixture initialization", 1

    def remember():
        """Capture exact new IDs immediately after each known fixture write."""
        with memory_lock, get_session_factory()() as session:
            capture_fixture_ids(session, stores, expected)

    def call(path, *, token=None, payload=None, method=None, raw=None, content_type=None, status=200, with_status=False):
        headers = {"Accept": "application/json", "Origin": "http://localhost:55173"}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = raw
        if payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        request = Request(options.frontend_url + path, headers=headers, data=body, method=method)
        try:
            response = urlopen(request, timeout=120)
        except HTTPError as error:
            response = error
        with response:
            content = response.read(4_000_001)
            require(len(content) <= 4_000_000 and b"password_hash" not in content)
            document = json.loads(content)
            allowed = {status} if isinstance(status, int) else status
            if response.status not in allowed:
                result["http_failure"] = {"path": path.split("?")[0], "status": response.status,
                                          "code": document.get("code") if isinstance(document, dict) else None}
                raise RuntimeError("Unexpected HTTP status; sensitive response suppressed.")
            if path.startswith((QUALITY, "/api/ml")):
                require("no-store" in response.headers.get("Cache-Control", ""))
            if response.status in {200, 201, 202} and body is not None and not path.startswith("/api/auth/"):
                remember()
            return (response.status, document) if with_status else document

    def passed(message):
        result["checks"].append(message)
        print("PASS " + message, flush=True)

    def intent(**fields):
        return {"idempotency_key": "p10-" + nonce + "-" + uuid4().hex, "reason": marker, **fields}

    def import_sales(admin, rows, source):
        headers = ["date", "invoice_number", "line_number", "sku", "quantity", "unit_price", "discount", "on_promotion"]
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerows(rows)
        boundary = "p10-" + uuid4().hex
        parts = []
        for key, value in [("import_type", "sales"), ("source_system", source)]:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="synthetic-phase10.csv"\r\nContent-Type: text/csv\r\n\r\n'.encode())
        parts.extend([output.getvalue().encode(), f"\r\n--{boundary}--\r\n".encode()])
        uploaded = call("/api/imports/upload", token=admin, method="POST", raw=b"".join(parts),
                        content_type=f"multipart/form-data; boundary={boundary}", status=201)
        mapped = call(f"/api/imports/{uploaded['id']}/mapping", token=admin,
                      payload={"columns": {name: name for name in headers}, "existing_policy": "skip", "date_format": "ISO"})
        require(mapped["status"] == "READY")
        completed = call(f"/api/imports/{uploaded['id']}/confirm", token=admin, payload={"revision": mapped["revision"]})
        require(completed["status"] == "COMPLETED" and completed["imported_rows"] == len(rows))
        return completed

    def context(session):
        store_id = next(iter(stores))
        user = session.scalar(select(User).where(User.email == emails[0]))
        store = session.get(Store, store_id)
        member = session.scalar(select(StoreMembership).where(StoreMembership.store_id == store_id, StoreMembership.user_id == user.id))
        require(user.id in users and store.code == codes[0])
        return AuthContext(user=user, store=store, membership=member)

    def no_operational_ml():
        with get_session_factory()() as session:
            for name, table in Base.metadata.tables.items():
                if name.startswith("ml_") and name not in NEW_TABLES and "store_id" in table.c:
                    rows = session.execute(select(table).where(table.c.store_id.in_(stores))).mappings().all()
                    if name == "ml_training_runs" and refusal_run is not None:
                        require(len(rows) == 1 and rows[0]["id"] == refusal_run["id"] and rows[0]["task_id"] == refusal_run["task_id"])
                        require(rows[0]["status"] == "FAILED" and rows[0]["active_slot"] is None and rows[0]["started_at"] is None and rows[0]["claim_token"] is None)
                        require([item["stage"] for item in rows[0]["stage_history"]] == ["QUEUED", "FAILED"])
                        require("Source facts, coverage or policy changed." in (rows[0]["error_summary"] or ""))
                    else:
                        require(not rows)
            registry = session.scalars(select(SalesSource).where(SalesSource.store_id.in_(stores))).all()
            require(registry and all(row.classification == "TEST" for row in registry))

    def broker_empty():
        """Inspect existing Kombu queue/ack counts only; never mutate Redis keys."""
        from kombu.transport.redis import Channel

        client = get_redis_client()
        queues = ["smartstock_ml" if priority == 0 else "smartstock_ml" + Channel.sep + str(priority)
                  for priority in Channel.priority_steps]
        return (all(client.llen(name) == 0 for name in queues)
                and client.hlen(Channel.unacked_key) == 0 and client.zcard(Channel.unacked_index_key) == 0)

    try:
        require(len(NEW_TABLES) == 7 and not artifact_root.exists())
        if options.verify_celery_refusal:
            require(broker_empty())
            with get_session_factory()() as session:
                require(not any(session.scalar(select(model.id).where(model.active_slot == 1).limit(1)) is not None
                                for model in (MLTrainingRun, MLModelRelease)))
        for health_path, service in (("/api/health", "smartstock-fastapi"),
                                     ("/api/health/database", "smartstock-mysql"),
                                     ("/api/health/redis", "smartstock-redis")):
            require(call(health_path) == {"service": service, "status": "ok"})
        passed("real frontend proxy reaches FastAPI liveness, MySQL SELECT1 and Redis PING successfully")
        for code in codes:
            with get_session_factory()() as session, session.begin():
                created = initialize_admin(session, InitialAdminInput(store_code=code, store_name=marker,
                    full_name="Synthetic reviewed-sales admin", email=emails[0], password=passwords[0]))
                require(created.created_store and created.created_membership and created.created_user is (not users))
                stores[created.store_id] = code
                users.add(created.user_id)
        remember()
        admin, foreign = [call("/api/auth/login", payload={"email": emails[0], "password": passwords[0], "store_code": code})["access_token"] for code in codes]
        cashier_user = call("/api/admin/users", token=admin, status=201,
                            payload={"full_name": "Synthetic reviewed-sales cashier", "email": emails[1], "password": passwords[1]})
        users.add(cashier_user["id"])
        cashier = call("/api/auth/login", payload={"email": emails[1], "password": passwords[1], "store_code": codes[0]})["access_token"]
        with get_session_factory()() as session:
            today = datetime.now(UTC).astimezone(store_zone(session.get(Store, next(iter(stores))))).date()
        day = today.isoformat()
        end, start = today - timedelta(days=1), today - timedelta(days=140)
        category = call("/api/categories", token=admin, status=201, payload={"name": marker})
        products = [call("/api/products", token=admin, status=201, payload={"category_id": category["id"],
                    "name": f"{marker} product {index}", "sku": f"P10-{index}-{nonce[:16]}", "barcode": f"0010{index}{nonce[:16]}",
                    "unit": "kg", "purchase_price": "1.00", "selling_price": "2.00", "minimum_stock": "1.000"}) for index in (1, 2)]
        supplier = call("/api/suppliers", token=admin, status=201, payload={"name": marker})
        call("/api/inventory/receipts", token=admin, status=201, payload={"supplier_id": supplier["id"],
             "idempotency_key": "p10-receive-" + nonce, "items": [{"product_id": products[0]["id"],
             "quantity_received": "10.000", "purchase_cost": "1.00", "batch_number": "P10-" + nonce}]})
        sales = []
        for quantity in ("2.000", "3.000"):
            quote = call("/api/pos/sales/quote", token=cashier, payload={"items": [{"product_id": products[0]["id"], "quantity": quantity}]})
            sales.append(call("/api/pos/sales", token=cashier, status=201, payload={"idempotency_key": "p10-sale-" + uuid4().hex,
                "items": [{"product_id": products[0]["id"], "quantity": quantity, "reviewed_unit_price": "2.00"}],
                "reviewed_total": quote["total"], "cash_tendered": "10.00"}))
        returned = call(f"/api/pos/sales/{sales[0]['id']}/returns", token=admin, status=201,
            payload={"idempotency_key": "p10-return-" + nonce, "reason": marker,
                     "items": [{"sale_item_id": sales[0]["items"][0]["id"], "quantity": "0.500", "restock": False, "condition": "DAMAGED"}]})
        require(returned["refund_amount"] == "1.00" and all(item["movement_id"] is None for item in returned["items"][0]["allocations"]))
        stock_path = f"/api/inventory/products/{products[0]['id']}/stock"
        stock = call(stock_path, token=admin)
        require(stock["on_hand_stock"] == "5.000")
        source_system = "SYNTHETIC_P10_" + nonce
        import_sales(admin, [[day, sales[0]["receipt_number"], "1", products[0]["sku"], "2.000", "2.00", "0", "false"],
                            [day, "OTHER-" + nonce, "1", products[0]["sku"], "3.000", "2.00", "0", "false"]], source_system)
        historical = [[(start + timedelta(days=offset)).isoformat(), f"SYNTHETIC-{nonce}-{offset}", "1", products[0]["sku"],
                       format(Decimal("1.125") + Decimal(offset % 14), ".3f"), "2.00", "0", "false"] for offset in range(140)]
        import_sales(admin, historical, source_system)
        require(call(stock_path, token=admin) == stock)
        operational = snapshot(only_stores=stores, operational=True)
        passed("actual receive, two cash POS sales, damaged return and two-stage current/historical CSV imports preserve exact stock; POS facts remain current-day native events")

        stage = "TEST source registry and conservative current-day overlap"
        sources = []
        for source, kind, namespace in [("LIVE_SMARTSTOCK_POS", "POS_LIVE", "UNMAPPED"), (source_system, "IMPORTED_HISTORY", "SMARTSTOCK_RECEIPT")]:
            sources.append(call(QUALITY + "/sources", token=admin, status=201, payload=intent(
                source_system=source, source_kind=kind, label=marker, classification="TEST", enabled=True,
                required_daily=True, scope="SYNTHETIC fixture source only", invoice_namespace=namespace, verification_reference=marker)))
        source_ids = sorted(source["id"] for source in sources)
        current_query = urlencode({"date_from": day, "date_to": day})
        recon = call(QUALITY + "/reconciliation?" + current_query, token=admin)
        require(recon["imported"]["gross_units"] == "5.000" and recon["pos"]["gross_units"] == "5.000" and recon["pos"]["return_units"] == "0.500")
        scanned = call(QUALITY + "/overlaps/scan", token=admin, status=201,
                       payload=intent(date_from=day, date_to=day, source_fingerprint=recon["source_fingerprint"]))
        exact = exact_receipt_overlap(scanned["cases"], sales[0])
        require(exact["category"] == "EXPLICIT_RECEIPT_MAPPING")
        current = call(QUALITY + "/days/" + day, token=admin)
        call(QUALITY + f"/overlaps/{exact['case_id']}/resolve", token=admin, status=201, payload=intent(
            expected_version=exact["version"], source_fingerprint=current["source_fingerprint"],
            decision="DUPLICATE_EXCLUDE_IMPORTED", evidence_reference=marker))
        require(call(QUALITY + "/reconciliation?" + current_query, token=admin)["overlaps"]["unresolved"] >= 1)
        product_scopes = [{"product_id": item["id"], "sku": item["sku"], "unit": item["unit"],
                           "identity_evidence_reference": "fixture://SYNTHETIC-unit-identity-" + nonce} for item in products]
        partial = call(PREFIX + "/assess", token=admin, status=201,
                       payload=intent(date_from=day, date_to=day, source_ids=source_ids, products=product_scopes))
        require(partial["status"] == "INELIGIBLE" and not partial["can_train"] and partial["blockers"])
        passed("explicit overlap resolution excludes one imported representation, preserves unresolved cases and blocks partial current-day assessment")

        stage = "140 explicit SYNTHETIC prior-day coverage reviews"
        for offset in range(140):
            local_day = (start + timedelta(days=offset)).isoformat()
            review = call(QUALITY + "/days/" + local_day, token=admin)
            saved = call(QUALITY + "/days/" + local_day + "/review", token=admin, status=201, payload=intent(
                expected_version=review["version"], source_fingerprint=review["source_fingerprint"],
                status="VERIFIED_COMPLETE", store_open=True, all_required_sources_accounted=True,
                applicable_product_ids=[item["id"] for item in products], scope_attestation=marker + " historical assortment and every fixture close covered",
                closure_reference=marker, known_interruptions=False,
                expected_sources=[{"source_id": identifier, "scope": "SYNTHETIC fixture source only",
                    "covered_from": local_day, "covered_to": local_day, "verified": True, "missing": False,
                    "close_reference": marker} for identifier in source_ids]))
            require(saved["effective_status"] == "VERIFIED_COMPLETE" and saved["version"] == 1)
            if (offset + 1) % 20 == 0:
                print(f"PROGRESS {offset + 1}/140 explicit SYNTHETIC coverage reviews", flush=True)
        require(snapshot(only_stores=stores, operational=True) == operational)
        assessment = intent(date_from=start.isoformat(), date_to=end.isoformat(), source_ids=source_ids, products=product_scopes)
        barrier = Barrier(2)

        def concurrent_assess(_):
            barrier.wait(timeout=15)
            return call(PREFIX + "/assess", token=admin, status={200, 201}, payload=assessment, with_status=True)

        stage = "bounded multiwindow immutable assessment and idempotency"
        with ThreadPoolExecutor(max_workers=2) as executor:
            replies = list(executor.map(concurrent_assess, (1, 2)))
        require(sorted(code for code, _ in replies) == [200, 201] and replies[0][1] == replies[1][1])
        dataset = replies[0][1]
        require(dataset["status"] == "INELIGIBLE" and not dataset["can_approve"] and not dataset["can_train"])
        require({item["code"] for item in dataset["blockers"]} == {"SOURCE_NOT_GENUINE"})
        require(dataset["counts"]["cells"] == 280 and dataset["counts"]["observed_cells"] == 140 and dataset["counts"]["verified_zero_cells"] == 140)
        require([item["cells"] for item in dataset["blocks"]] == [62, 62, 62, 62, 32] and dataset["events_total"] == 1)
        with get_session_factory()() as session:
            intents = session.scalars(select(ReviewedDatasetWriteIntent).where(
                ReviewedDatasetWriteIntent.store_id == next(iter(stores)),
                ReviewedDatasetWriteIntent.idempotency_key == assessment["idempotency_key"])).all()
            audits = session.scalars(select(ReviewedDatasetEvent).where(
                ReviewedDatasetEvent.store_id == next(iter(stores)), ReviewedDatasetEvent.dataset_id == dataset["id"])).all()
            require(len(intents) == len(audits) == 1 and intents[0].result == dataset and audits[0].action == "ASSESS")
        lineage = []
        for page in range(1, 4):
            listing = call(PREFIX + f"/{dataset['id']}/lineage?" + urlencode({"page": page, "page_size": 100}), token=admin)
            require(listing["total"] == 280)
            lineage.extend(listing["items"])
        require(len(lineage) == 280 and all(cell["quantity"] == "0.000" for cell in lineage if cell["product_id"] == products[1]["id"]))
        require(all(Decimal(cell["quantity"]) > 0 for cell in lineage if cell["product_id"] == products[0]["id"]))
        call(PREFIX + "/assess", token=admin, status=409, payload=assessment | {"reason": marker + " different content"})
        approval = intent(expected_version=dataset["version"], manifest_hash=dataset["manifest_hash"],
                          review_acknowledged=True, unit_identity_acknowledged=True, evidence_reference=marker)
        call(PREFIX + f"/{dataset['id']}/approve", token=admin, status=422, payload=approval)
        training = {"dataset_type": "reviewed_sales", "reviewed_dataset_id": dataset["id"], "data_fingerprint": dataset["manifest_hash"],
                    "horizon": 7, "preset": "development", "request_key": "p10-train-" + uuid4().hex}
        call("/api/ml/training-runs", token=admin, payload=training, status={409, 422})
        call(PREFIX, status=401)
        call(PREFIX, token=cashier, status=403)
        call(PREFIX + f"/{dataset['id']}", token=foreign, status=404)
        call(PREFIX + f"/{dataset['id']}/lineage", token=foreign, status=404)
        call(PREFIX + f"/{dataset['id']}/events", token=foreign, status=404)
        no_operational_ml()
        require(snapshot(only_stores=stores, operational=True) == operational)
        passed("31+31+31+31+16 windows preserve 280 exact observed/verified-zero cells; TEST remains ineligible; concurrent assessment commits one audit/intent; refusal, authorization and no-store checks pass")

        stage = "isolated local engineering approval, never a production source promotion"
        local_assess = DatasetAssessment.model_validate(assessment | intent(reason=marker + " LOCAL ENGINEERING HARNESS ONLY"))
        real_assemble = reviewed_data.assemble_reviewed

        def engineering_assembler(session, store, selection, settings=None):
            actual = real_assemble(session, store, selection, settings)
            if store.id != next(iter(stores)):
                return actual
            require(selection == local_assess.model_dump(mode="json", exclude={"idempotency_key", "reason"}))
            require(actual["blockers"] and {item["code"] for item in actual["blockers"]} == {"SOURCE_NOT_GENUINE"})
            simulated = deepcopy(actual)
            require(all(cell["quantity"] is not None and not cell["blockers"] for block in simulated["blocks"] for cell in block["rows"]))
            frame = frame_from_cells([cell for block in simulated["blocks"] for cell in block["rows"]])
            simulated["eligibility"] = assess_eligibility(frame, audit_observations(frame), settings)
            require(simulated["eligibility"]["can_train"])
            simulated["blockers"] = []
            simulated["warnings"] = list(simulated["warnings"]) + ["SYNTHETIC LOCAL ENGINEERING HARNESS ONLY; native sources remain TEST and production admission must refuse."]
            simulated["manifest_hash"] = reviewed_data.digest({key: value for key, value in simulated.items() if key not in {"blocks", "manifest_hash"}})
            return simulated

        with patch.object(reviewed_data, "assemble_reviewed", engineering_assembler):
            with get_session_factory()() as session:
                local_dataset, replayed = reviewed_datasets.assess(session, context(session), local_assess)
                require(not replayed and local_dataset["status"] == "AWAITING_APPROVAL")
            remember()
            local_approve = DatasetApproval.model_validate(intent(expected_version=local_dataset["version"], manifest_hash=local_dataset["manifest_hash"],
                review_acknowledged=True, unit_identity_acknowledged=True, evidence_reference=marker + " LOCAL ENGINEERING HARNESS ONLY",
                reason=marker + " LOCAL ENGINEERING HARNESS ONLY"))
            with get_session_factory()() as session:
                approved, replayed = reviewed_datasets.approve(session, context(session), local_dataset["id"], local_approve)
                require(not replayed and approved["status"] == "APPROVED" and approved["version"] == 2)
            remember()
            if options.verify_celery_refusal:
                stage = "real Redis admission of one UUID-owned SYNTHETIC refusal task"
                require(broker_empty())
                request = TrainingRequest.model_validate(training | {"reviewed_dataset_id": approved["id"],
                    "data_fingerprint": approved["manifest_hash"], "request_key": "p10-" + nonce + "-celery"})
                with get_session_factory()() as session:
                    refusal_run, created = ml.create_run(session, context(session), request)
                    require(created and refusal_run["status"] == "QUEUED" and refusal_run["store_id"] == next(iter(stores)))
                remember()
                print("CELERY_REFUSAL_TASK " + refusal_run["task_id"], flush=True)
        require(reviewed_data.assemble_reviewed is real_assemble)
        if options.verify_celery_refusal:
            stage = "unpatched real Celery worker refuses TEST before claim or fitting"
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                live = call(f"/api/ml/training-runs/{refusal_run['id']}", token=admin)
                if live["status"] == "FAILED" and broker_empty():
                    refusal_acked = True
                    break
                require(live["status"] in {"QUEUED", "FAILED"})
                time.sleep(0.5)
            require(refusal_acked)
            no_operational_ml()
            with get_session_factory()() as session:
                dataset_audit = session.get(DatasetRecord, approved["id"])
                require(dataset_audit.version == 3 and dataset_audit.status == "APPROVED")
                require(len(session.scalars(select(ReviewedDatasetEvent).where(
                    ReviewedDatasetEvent.dataset_id == approved["id"], ReviewedDatasetEvent.action == "TRAIN_SUBMIT")).all()) == 1)
            result["celery_refusal"] = {"label": "SYNTHETIC REAL WORKER REFUSAL ONLY; not a trained operational model",
                "run_id": refusal_run["id"], "task_id": refusal_run["task_id"], "status": "FAILED",
                "stages": ["QUEUED", "FAILED"], "started_at_is_null": True, "claim_token_is_null": True,
                "broker_acknowledged": True, "model_evaluation_release_rows": 0, "native_sources_remain_test": True}
            operational = snapshot(only_stores=stores, operational=True)
            passed("real Redis task reaches the unpatched Celery worker and fails native TEST provenance before claim/fitting; exact failed-run audit retained, broker acknowledged, no model/evaluation/release produced")
        current_approved = call(PREFIX + f"/{approved['id']}", token=admin)
        require(current_approved["status"] == "APPROVED" and not current_approved["can_train"])
        call("/api/ml/training-runs", token=admin, payload=training | {"reviewed_dataset_id": approved["id"],
             "data_fingerprint": approved["manifest_hash"], "request_key": "p10-train-" + uuid4().hex}, status={409, 422})
        no_operational_ml()
        passed("local pure-assembler engineering harness persists a SYNTHETIC approval with native TEST policy intact; restored production HTTP admission refuses it and exposes can_train=false")

        stage = "actual pure controlled XGBoost experiment from exact assembled cells"
        frame = frame_from_cells(lineage)
        quality = audit_observations(frame)
        eligibility = assess_eligibility(frame, quality, get_settings())
        require(eligibility["status"] == "XGBOOST_ELIGIBLE")
        synthetic = Dataset("reviewed_sales", frame,
            {"label": "SYNTHETIC LOCAL ENGINEERING FIXTURE ONLY - NOT RETAIL", "engineering_harness_only": True,
             "reviewed_dataset_id": dataset["id"], "reviewed_manifest_hash": dataset["manifest_hash"],
             "source_classifications": [item["classification"] for item in sources], "source_cells_sha256": reviewed_data.digest(lineage)},
            dataset["manifest_hash"], quality, eligibility)
        experiment, model, encoders = run_experiment(synthetic)
        require(model is not None and len(FEATURE_NAMES) == 20 and model.n_features_in_ == 20)
        require(experiment["splits"]["origin_count"] == 3 and len(experiment["splits"]["validation_origins"]) == 2)
        require(any(item["name"] == "xgboost" for item in experiment["candidates"]) and validated_config()["n_estimators"] == 60)
        settings = get_settings().model_copy(update={"ml_artifact_dir": artifact_root})
        saved = save_artifact(dataset=synthetic, store_id=next(iter(stores)), run_id="synthetic_" + nonce,
                              config=validated_config(), model=model, encoders=encoders, result=experiment, settings=settings)
        for filename in ("model.json", "manifest.json"):
            path = artifact_root / Path(saved["artifact_ref"]).parent / filename
            require(path.is_file())
            artifact_files[path] = checksum(path)
        restored, native = load_native_artifact(artifact_root, saved["artifact_ref"], saved["manifest_sha256"])
        require(restored is not None and restored.n_features_in_ == 20 and native["dependency_versions"] == _versions())
        require(native["dataset_provenance"]["engineering_harness_only"] and native["model_sha256"] == artifact_files[artifact_root / native["model_ref"]])
        result["synthetic_experiment"] = {"label": synthetic.manifest["label"], "features": len(FEATURE_NAMES),
            "estimators": 60, "validation_origins": 2, "test_origins": 1, "cells": len(frame),
            "manifest_sha256": saved["manifest_sha256"], "native_model_sha256": native["model_sha256"],
            "dependency_versions": native["dependency_versions"], "selection": experiment["selection"],
            "validation_metrics": experiment["metrics"]["validation"], "test_metrics": experiment["metrics"]["test"],
            "operational_model_registered": False}
        no_operational_ml()
        passed("actual CPU60-tree XGBoost and baselines use exactly 280 assembled SYNTHETIC cells, existing20features and2validation/1test origins; temporary native artifact hashes/load/dependencies verified without successful SQL training/model registration")

        stage = "restart persistence of ineligible and engineering-approved immutable manifests"
        saved_detail = call(PREFIX + f"/{dataset['id']}", token=admin)
        saved_approved = call(PREFIX + f"/{approved['id']}", token=admin)
        receipt = call(f"/api/pos/sales/{sales[0]['id']}", token=cashier)
        if options.pause_for_restart:
            print("RESTART_READY: reload only this project's FastAPI, then send Enter.", flush=True)
            require(bool(sys.stdin.readline()))
        require(call(PREFIX + f"/{dataset['id']}", token=admin) == saved_detail)
        require(call(PREFIX + f"/{approved['id']}", token=admin) == saved_approved)
        require(call(PREFIX + "/assess", token=admin, payload=assessment) == dataset)
        require(call(PREFIX + "/assess", token=admin, payload=local_assess.model_dump(mode="json")) == local_dataset)
        require(call(PREFIX + f"/{approved['id']}/approve", token=admin, payload=local_approve.model_dump(mode="json")) == approved)
        require(call(f"/api/pos/sales/{sales[0]['id']}", token=cashier) == receipt and call(stock_path, token=admin) == stock)
        passed("ineligible and explicitly engineering-approved manifest IDs/hashes/lineage/audit/intents and original receipt survive restart; exact operation retries replay immutable results")

        stage = "late native import marks historical coverage and immutable datasets stale"
        import_sales(admin, [[end.isoformat(), "LATE-" + nonce, "1", products[1]["sku"], "0.125", "2.00", "0", "false"]], source_system)
        operational = snapshot(only_stores=stores, operational=True)
        stale = call(PREFIX + f"/{dataset['id']}", token=admin)
        stale_approved = call(PREFIX + f"/{approved['id']}", token=admin)
        require(stale["stale"] and stale_approved["stale"] and not stale_approved["can_train"])
        require(stale["manifest_hash"] == dataset["manifest_hash"] and stale["blocks"] == dataset["blocks"])
        require(call(QUALITY + "/days/" + end.isoformat(), token=admin)["effective_status"] == "STALE")
        later_lineage = []
        for page in range(1, 4):
            later_lineage.extend(call(PREFIX + f"/{dataset['id']}/lineage?" + urlencode({"page": page, "page_size": 100}), token=admin)["items"])
        require(later_lineage == lineage and call(stock_path, token=admin) == stock)
        with get_session_factory()() as session:
            actual = session.get(DatasetRecord, dataset["id"])
            require(actual.manifest_hash == dataset["manifest_hash"])
            require(len(session.scalars(select(ReviewedDatasetBlock).where(ReviewedDatasetBlock.dataset_id == actual.id)).all()) == 5)
            require(len(session.scalars(select(ReviewedDatasetEvent).where(ReviewedDatasetEvent.dataset_id == actual.id)).all()) == 1)
        no_operational_ml()
        require(snapshot(only_stores=stores, operational=True) == operational)
        require(snapshot(exclude_stores=stores, exclude_users=users) == original and protected_files() == protected)
        result.update(restart_checked=options.pause_for_restart, native_sources_remain_test=True,
                      concurrent_assessment_statuses=sorted(code for code, _ in replies),
                      original_38_tables_unchanged_during_flow=True, protected_files_unchanged=True,
                      no_completed_training_models_releases=True, real_celery_refusal_checked=options.verify_celery_refusal)
        passed("late confirmed import invalidates historical zero coverage and both manifests without rewriting their original cells/audits; original38tables and protected config/archive/artifact hashes remain unchanged")
        outcome = 0
    except Exception as error:  # noqa: BLE001 - credentials, rows and exception messages stay private
        result["failure"] = {"stage": stage, "error_type": type(error).__name__}
        print(f"FAIL at {stage} ({type(error).__name__}); sensitive details suppressed.", file=sys.stderr, flush=True)
    finally:
        if stores:
            try:
                if refusal_run is not None:
                    require(refusal_acked and broker_empty())
                    no_operational_ml()
                with get_session_factory()() as session, session.begin():
                    actual_stores = session.scalars(select(Store).where(Store.id.in_(stores)).order_by(Store.id).with_for_update()).all()
                    require(len(actual_stores) == len(stores) and all(store.code == stores[store.id] and store.name == marker for store in actual_stores))
                    # A failed HTTP response may follow a durable COMMIT. The
                    # Store locks wait for that transaction before a fresh
                    # snapshot captures IDs missed by success-only remember().
                    # Existing ownership proofs still run before any deletion.
                    capture_fixture_ids(session, stores, expected)
                    actual_users = session.scalars(select(User).where(User.id.in_(users))).all()
                    require(len(actual_users) == len(users) and {user.email for user in actual_users} <= set(emails))
                    require(not session.scalars(select(StoreMembership).where(StoreMembership.user_id.in_(users), StoreMembership.store_id.not_in(stores))).all())
                    require(all(member.user_id in users for member in session.scalars(select(StoreMembership).where(StoreMembership.store_id.in_(stores)))))
                    tables = [table for table in reversed(Base.metadata.sorted_tables) if "store_id" in table.c]
                    for table in tables:
                        rows = list(session.execute(select(table).where(table.c.store_id.in_(stores))).mappings())
                        require({row["id"] for row in rows} == expected[table.name])
                        for actor in ("created_by_user_id", "actor_user_id", "user_id"):
                            if actor in table.c:
                                require(all(row[actor] is None or row[actor] in users for row in rows))
                        if table.name in {"sales_quality_write_intents", "ml_reviewed_dataset_write_intents"}:
                            require(all(row["idempotency_key"].startswith("p10-" + nonce) for row in rows))
                    # Ownership proofs finish before any individual captured-ID delete.
                    for table in tables:
                        for identifier in sorted(expected[table.name]):
                            session.execute(delete(table).where(table.c.id == identifier, table.c.store_id.in_(stores)))
                    for identifier in sorted(users):
                        session.execute(delete(User).where(User.id == identifier, User.email.in_(emails)))
                    for identifier, code in stores.items():
                        session.execute(delete(Store).where(Store.id == identifier, Store.code == code, Store.name == marker))
                result["cleanup"] = "Only individual exact captured UUID-owned fixture records removed"
                print("Cleaned only individually captured UUID-owned synthetic records.", flush=True)
            except Exception as error:  # noqa: BLE001 - uncertain records are retained, never forced
                result["cleanup"] = "INCOMPLETE: uncertain fixture records retained; " + type(error).__name__
                print("Cleanup ownership proof failed; fixtures retained for review.", file=sys.stderr, flush=True)
                outcome = 1
        try:
            if artifact_files:
                require(artifact_root.parent.resolve() == (PROJECT / "data/processed").resolve())
                require(artifact_root.name == "phase10-synthetic-artifacts-" + nonce)
                actual_files = {path for path in artifact_root.rglob("*") if path.is_file()}
                require(actual_files == set(artifact_files))
                for path, expected_hash in artifact_files.items():
                    require(artifact_root.resolve() in path.resolve().parents and not any(parent.is_symlink() or parent.is_junction() for parent in (path, *path.parents)))
                    require(checksum(path) == expected_hash)
                for path in artifact_files:
                    path.unlink()
                for directory in sorted((path for path in artifact_root.rglob("*") if path.is_dir()), key=lambda path: len(path.parts), reverse=True):
                    directory.rmdir()
                artifact_root.rmdir()
                result["temporary_artifact_cleanup"] = "Only two exact generated native artifact files and their empty UUID namespace removed"
        except Exception as error:  # noqa: BLE001 - retain unexpected filesystem contents
            result["temporary_artifact_cleanup"] = "INCOMPLETE: exact files retained; " + type(error).__name__
            outcome = 1
        result["final_original_38_tables_match"] = snapshot() == original
        result["final_protected_files_match"] = protected_files() == protected
        if not result["final_original_38_tables_match"] or not result["final_protected_files_match"]:
            outcome = 1
        result["success"] = outcome == 0
        atomic_json(evidence, result)
        print("Evidence:", evidence.name, flush=True)
        close_database()
    return outcome


def frame_from_cells(cells):
    """Convert exact, already-assembled Decimal strings at the explicit ML boundary."""
    require(all(cell["quantity"] is not None for cell in cells))
    return _dates(pd.DataFrame([{"series_id": f"product:{cell['product_id']}", "entity": str(cell["product_id"]),
        "group": "category-not-used-without-asof-history", "date": cell["local_date"], "target": cell["quantity"]} for cell in cells]))


if __name__ == "__main__":
    raise SystemExit(main())
