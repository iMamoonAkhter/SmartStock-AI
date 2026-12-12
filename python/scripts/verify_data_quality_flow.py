"""Synthetic Phase9 HTTP/proxy verification with exact owned-record cleanup.

No existing user is logged in or modified. Credentials live only in memory.
Optional restart mode requires an interactive terminal and an owned API reload.
"""

import argparse
import csv
import hashlib
import io
import json
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.database import Base, close_database, get_session_factory
from app.ml.data import atomic_json
from app.models import Store, StoreMembership, User
from app.services.bootstrap import InitialAdminInput, initialize_admin
from app.services.inventory import store_zone

PROJECT = Path(__file__).resolve().parents[2]
PREFIX = "/api/data-quality"
QUALITY_TABLES = frozenset({
    "sales_source_registry", "sales_source_events", "sales_day_coverage",
    "sales_day_coverage_events", "sales_overlap_cases", "sales_overlap_resolutions",
    "sales_training_preview_snapshots", "sales_quality_write_intents",
})


def require(condition):
    if not condition:
        raise RuntimeError("Synthetic verification or exact fixture ownership proof failed.")


def snapshot(*, exclude_stores=(), exclude_users=(), only_stores=()):
    """Hash all Phase1-8 facts without printing rows or including quality writes."""
    result = {}
    with get_session_factory()() as session:
        for name, table in Base.metadata.tables.items():
            if name in QUALITY_TABLES:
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
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-url", default="http://127.0.0.1:55173", choices=["http://127.0.0.1:55173"])
    parser.add_argument("--pause-for-restart", action="store_true")
    options = parser.parse_args()
    if get_settings().app_env != "development" or sys.flags.optimize:
        print("Run only nonoptimized development verification.")
        return 1
    nonce = uuid4().hex
    marker = "SYNTHETIC Phase9 " + nonce
    codes = [f"P9VERIFY-{letter}-{nonce.upper()}" for letter in ("A", "B")]
    emails = [f"p9-{role}-{nonce}@example.com" for role in ("admin", "cashier")]
    passwords = ["Aa7!" + secrets.token_urlsafe(32) for _ in emails]
    stores, users = {}, set()
    expected = {name: set() for name in Base.metadata.tables}
    original = snapshot()
    result = {"label": "SYNTHETIC fixture evidence only, not genuine retail source verification", "checks": []}
    evidence = PROJECT / "data/processed" / f"phase9-live-evidence-{nonce}.json"
    stage, outcome = "UUID-owned fixture initialization", 1

    def remember():
        """Capture exact generated IDs following each known explicit HTTP write."""
        with get_session_factory()() as session:
            for name, table in Base.metadata.tables.items():
                if "store_id" in table.c:
                    identifiers = set(session.scalars(select(table.c.id).where(table.c.store_id.in_(stores))))
                    require(expected[name] <= identifiers)
                    expected[name] = identifiers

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
            response = urlopen(request, timeout=60)
        except HTTPError as error:
            response = error
        with response:
            content = response.read(2_000_000)
            require(b"password_hash" not in content)
            document = json.loads(content)
            allowed = {status} if isinstance(status, int) else status
            if response.status not in allowed:
                result["http_failure"] = {"path": path.split("?")[0], "status": response.status,
                                          "code": document.get("code") if isinstance(document, dict) else None}
                raise RuntimeError("Unexpected HTTP status; sensitive response suppressed.")
            if path.startswith(PREFIX):
                require("no-store" in response.headers.get("Cache-Control", ""))
            if response.status in {200, 201} and body is not None and not path.startswith("/api/auth/"):
                remember()
            return (response.status, document) if with_status else document

    def passed(message):
        result["checks"].append(message)
        print("PASS " + message, flush=True)

    def intent(**fields):
        return {"idempotency_key": "p9-" + nonce + "-" + uuid4().hex, "reason": marker, **fields}

    def import_sales(admin, rows, source):
        headers = ["date", "invoice_number", "line_number", "sku", "quantity", "unit_price", "discount", "on_promotion"]
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerows(rows)
        boundary = "p9-" + uuid4().hex
        parts = []
        for key, value in [("import_type", "sales"), ("source_system", source)]:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="synthetic-phase9.csv"\r\nContent-Type: text/csv\r\n\r\n'.encode())
        parts.extend([output.getvalue().encode(), f"\r\n--{boundary}--\r\n".encode()])
        uploaded = call("/api/imports/upload", token=admin, method="POST", raw=b"".join(parts),
                        content_type=f"multipart/form-data; boundary={boundary}", status=201)
        mapped = call(f"/api/imports/{uploaded['id']}/mapping", token=admin,
                      payload={"columns": {name: name for name in headers}, "existing_policy": "skip", "date_format": "ISO"})
        require(mapped["status"] == "READY")
        completed = call(f"/api/imports/{uploaded['id']}/confirm", token=admin, payload={"revision": mapped["revision"]})
        require(completed["status"] == "COMPLETED" and completed["imported_rows"] == len(rows))
        return completed

    try:
        for code in codes:
            with get_session_factory()() as session, session.begin():
                created = initialize_admin(session, InitialAdminInput(store_code=code, store_name=marker,
                    full_name="Synthetic source-quality admin", email=emails[0], password=passwords[0]))
                require(created.created_store and created.created_membership)
                require(created.created_user is (not users))
                stores[created.store_id] = code
                users.add(created.user_id)
        remember()
        tokens = [call("/api/auth/login", payload={"email": emails[0], "password": passwords[0], "store_code": code})["access_token"] for code in codes]
        admin, foreign = tokens
        cashier_user = call("/api/admin/users", token=admin, status=201,
                            payload={"full_name": "Synthetic source-quality cashier", "email": emails[1], "password": passwords[1]})
        users.add(cashier_user["id"])
        cashier = call("/api/auth/login", payload={"email": emails[1], "password": passwords[1], "store_code": codes[0]})["access_token"]
        with get_session_factory()() as session:
            today = datetime.now(UTC).astimezone(store_zone(session.get(Store, next(iter(stores))))).date()
        day, zero_day, incomplete_day = today.isoformat(), (today - timedelta(days=1)).isoformat(), (today - timedelta(days=2)).isoformat()
        category = call("/api/categories", token=admin, status=201, payload={"name": marker})
        products = [call("/api/products", token=admin, status=201, payload={"category_id": category["id"],
                    "name": f"{marker} product {index}", "sku": f"P9-{index}-{nonce[:16]}", "barcode": f"0009{index}{nonce[:16]}",
                    "unit": "kg", "purchase_price": "1.00", "selling_price": "2.00", "minimum_stock": "1.000"}) for index in (1, 2)]
        supplier = call("/api/suppliers", token=admin, status=201, payload={"name": marker})
        call("/api/inventory/receipts", token=admin, status=201, payload={"supplier_id": supplier["id"],
             "idempotency_key": "p9-receive-" + nonce, "items": [{"product_id": products[0]["id"],
             "quantity_received": "10.000", "purchase_cost": "1.00", "batch_number": "P9-" + nonce}]})
        sales = []
        for quantity in ("2.000", "3.000"):
            quote = call("/api/pos/sales/quote", token=cashier, payload={"items": [{"product_id": products[0]["id"], "quantity": quantity}]})
            sales.append(call("/api/pos/sales", token=cashier, status=201, payload={"idempotency_key": "p9-sale-" + uuid4().hex,
                "items": [{"product_id": products[0]["id"], "quantity": quantity, "reviewed_unit_price": "2.00"}],
                "reviewed_total": quote["total"], "cash_tendered": "10.00"}))
        returned = call(f"/api/pos/sales/{sales[0]['id']}/returns", token=admin, status=201,
            payload={"idempotency_key": "p9-return-" + nonce, "reason": marker,
                     "items": [{"sale_item_id": sales[0]["items"][0]["id"], "quantity": "0.500", "restock": False, "condition": "DAMAGED"}]})
        require(returned["refund_amount"] == "1.00" and all(item["movement_id"] is None for item in returned["items"][0]["allocations"]))
        stock_path = f"/api/inventory/products/{products[0]['id']}/stock"
        require(call(stock_path, token=admin)["on_hand_stock"] == "5.000")
        before_import = call(stock_path, token=admin)
        source_system = "SYNTHETIC_P9_" + nonce
        import_sales(admin, [[day, sales[0]["receipt_number"], "1", products[0]["sku"], "2.000", "2.00", "0", "false"],
                            [day, "OTHER-" + nonce, "1", products[0]["sku"], "3.000", "2.00", "0", "false"],
                            [day, "SEPARATE-" + nonce, "1", products[1]["sku"], "0.125", "2.00", "0", "false"]], source_system)
        require(call(stock_path, token=admin) == before_import)
        operational = snapshot(only_stores=stores)
        passed("real two-stage external import and two cash POS sales remain separate; damaged return changes no stock; exact fractional facts retained")

        stage = "source provenance, conservative overlaps and ADMIN authorization"
        discovered = call(PREFIX + "/sources", token=admin)
        require(any(item["source_system"] == source_system for item in discovered["discovered"]))
        sources = []
        for source, kind, namespace in [("LIVE_SMARTSTOCK_POS", "POS_LIVE", "UNMAPPED"), (source_system, "IMPORTED_HISTORY", "SMARTSTOCK_RECEIPT")]:
            sources.append(call(PREFIX + "/sources", token=admin, status=201, payload=intent(
                source_system=source, source_kind=kind, label=marker, classification="TEST", enabled=True,
                required_daily=True, scope="SYNTHETIC fixture source only", invoice_namespace=namespace, verification_reference=marker)))
        source_ids = [source["id"] for source in sources]
        query = urlencode({"date_from": day, "date_to": day})
        reconciliation = call(PREFIX + "/reconciliation?" + query, token=admin)
        require(reconciliation["imported"]["gross_units"] == "5.125" and reconciliation["pos"]["gross_units"] == "5.000")
        require(reconciliation["pos"]["return_units"] == "0.500" and reconciliation["pos"]["refund_amount"] == "1.00")
        overlaps = call(PREFIX + "/overlaps?" + query, token=admin)
        require(overlaps["total"] >= 2 and all(not item["persisted"] for item in overlaps["items"]))
        scan_intent = intent(date_from=day, date_to=day, source_fingerprint=reconciliation["source_fingerprint"])
        scanned = call(PREFIX + "/overlaps/scan", token=admin, status=201, payload=scan_intent)
        require(call(PREFIX + "/overlaps/scan", token=admin, payload=scan_intent) == scanned)
        cases = scanned["cases"]
        exact = next(case for case in cases if case["imported"]["invoice_number"] == sales[0]["receipt_number"])
        require(exact["category"] == "EXPLICIT_RECEIPT_MAPPING")
        current_day = call(PREFIX + "/days/" + day, token=admin)
        resolution_intent = intent(expected_version=exact["version"], source_fingerprint=current_day["source_fingerprint"],
                                   decision="DUPLICATE_EXCLUDE_IMPORTED", evidence_reference=marker)
        resolved = call(PREFIX + f"/overlaps/{exact['case_id']}/resolve", token=admin, status=201, payload=resolution_intent)
        require(resolved["status"] == "RESOLVED" and call(PREFIX + f"/overlaps/{exact['case_id']}/resolve", token=admin, payload=resolution_intent) == resolved)
        remaining = call(PREFIX + "/reconciliation?" + query, token=admin)
        require(remaining["overlaps"]["unresolved"] >= 1)
        preview_intent = intent(date_from=day, date_to=day, source_ids=source_ids, source_fingerprint=remaining["source_fingerprint"])
        blocked = call(PREFIX + "/training-preview", token=admin, status=201, payload=preview_intent)
        require(blocked["status"] in {"INELIGIBLE", "REQUIRES_REVIEW"} and not blocked["training_connected"] and blocked["blockers"])
        call(PREFIX + "/summary", token=cashier, status=403)
        call(PREFIX + "/sources", token=cashier, status=403)
        call(PREFIX + f"/overlaps/{exact['case_id']}", token=foreign, status=404)
        call(PREFIX + f"/training-preview/{blocked['id']}", token=foreign, status=404)
        require(snapshot(only_stores=stores) == operational)
        passed("explicit namespace mapping creates candidates, never auto-merges; audited duplicate exclusion preserves unresolved cases and blocks training preview; RBAC and foreign404 pass")

        stage = "incomplete coverage, exact zero evidence and concurrent same-key review"
        incomplete = call(PREFIX + "/days/" + incomplete_day, token=admin)
        incomplete_intent = intent(expected_version=incomplete["version"], source_fingerprint=incomplete["source_fingerprint"],
            status="INCOMPLETE", store_open=True, all_required_sources_accounted=False,
            scope_attestation=marker + " missing fixture closes", closure_reference="", known_interruptions=False, expected_sources=[])
        reviewed_incomplete = call(PREFIX + "/days/" + incomplete_day + "/review", token=admin, status=201, payload=incomplete_intent)
        require(reviewed_incomplete["effective_status"] == "INCOMPLETE")
        zero = call(PREFIX + "/days/" + zero_day, token=admin)
        zero_intent = intent(expected_version=zero["version"], source_fingerprint=zero["source_fingerprint"],
            status="VERIFIED_COMPLETE", store_open=True, all_required_sources_accounted=True,
            applicable_product_ids=[product["id"] for product in products],
            scope_attestation=marker + " every fixture till and export covered", closure_reference=marker,
            known_interruptions=False, expected_sources=[{"source_id": identifier, "scope": "SYNTHETIC fixture source only",
            "covered_from": zero_day, "covered_to": zero_day, "verified": True, "missing": False, "close_reference": marker} for identifier in source_ids])
        barrier = Barrier(2)

        def concurrent_review(_):
            barrier.wait(timeout=15)
            return call(PREFIX + "/days/" + zero_day + "/review", token=admin, status={200, 201}, payload=zero_intent, with_status=True)

        with ThreadPoolExecutor(max_workers=2) as executor:
            replies = list(executor.map(concurrent_review, (1, 2)))
        require(sorted(status for status, _ in replies) == [200, 201] and replies[0][1] == replies[1][1])
        verified = call(PREFIX + "/days/" + zero_day, token=admin)
        require(verified["effective_status"] == "VERIFIED_COMPLETE" and verified["version"] == 1 and len(verified["events"]) == 1)
        zero_context = call(PREFIX + "/reconciliation?" + urlencode({"date_from": zero_day, "date_to": zero_day}), token=admin)
        zero_preview = call(PREFIX + "/training-preview", token=admin, status=201, payload=intent(
            date_from=zero_day, date_to=zero_day, source_ids=source_ids, source_fingerprint=zero_context["source_fingerprint"]))
        require(any(row["observed_kind"] == "VERIFIED_ZERO" and row["quantity"] == "0.000" for row in zero_preview["rows"]))
        require(zero_preview["status"] == "INELIGIBLE" and not zero_preview["training_connected"] and snapshot(only_stores=stores) == operational)
        passed("missing coverage remains incomplete; explicitly synthetic prior open-day close evidence permits true observed zero; concurrent identical review commits one audit version")

        stage = "late source changes, immutable stale preview and audited reopen"
        import_sales(admin, [[zero_day, "LATE-" + nonce, "1", products[0]["sku"], "0.125", "2.00", "0", "false"]], source_system)
        require(call(stock_path, token=admin) == before_import)
        operational = snapshot(only_stores=stores)
        stale_day = call(PREFIX + "/days/" + zero_day, token=admin)
        require(stale_day["effective_status"] in {"STALE", "REOPENED"} and stale_day["version"] == 1)
        stale_preview = call(PREFIX + f"/training-preview/{zero_preview['id']}", token=admin)
        require(stale_preview["stale"] and stale_preview["checksum"] == zero_preview["checksum"] and stale_preview["rows"] == zero_preview["rows"])
        reopen_intent = intent(expected_version=stale_day["version"], source_fingerprint=stale_day["source_fingerprint"])
        reopened = call(PREFIX + "/days/" + zero_day + "/reopen", token=admin, status=201, payload=reopen_intent)
        current = call(PREFIX + "/days/" + zero_day, token=admin)
        require(current["status"] == "REOPENED" and current["version"] == 2 and len(current["events"]) == 2)
        require(snapshot(only_stores=stores) == operational and snapshot(exclude_stores=stores, exclude_users=users) == original)
        passed("late confirmed import invalidates reviewed zero and saved preview without rewriting evidence; explicit reopen appends version2; all operational reads preserve facts")

        stage = "owned API restart persistence"
        receipt = call(f"/api/pos/sales/{sales[0]['id']}", token=cashier)
        if options.pause_for_restart:
            print("RESTART_READY: reload only this project's FastAPI, then send Enter.", flush=True)
            require(bool(sys.stdin.readline()))
        require(call(PREFIX + "/days/" + zero_day, token=admin) == current)
        require(call(PREFIX + "/days/" + zero_day + "/reopen", token=admin, payload=reopen_intent) == reopened)
        require(call(PREFIX + f"/training-preview/{zero_preview['id']}", token=admin) == stale_preview)
        require(call(f"/api/pos/sales/{sales[0]['id']}", token=cashier) == receipt)
        require(call(stock_path, token=admin) == before_import)
        require(snapshot(only_stores=stores) == operational and snapshot(exclude_stores=stores, exclude_users=users) == original)
        result.update(restart_checked=options.pause_for_restart, operational_tables_unchanged_by_quality=True,
                      original_30_tables_unchanged_during_flow=True, zero_review_concurrent_statuses=sorted(status for status, _ in replies))
        passed("saved source-quality evidence, stale preview, original POS receipt and exact balances survive API restart with identical review replay")
        outcome = 0
    except Exception as error:  # noqa: BLE001 - private data and exception messages stay suppressed
        result["failure"] = {"stage": stage, "error_type": type(error).__name__}
        print(f"FAIL at {stage} ({type(error).__name__}); sensitive details suppressed.", file=sys.stderr, flush=True)
    finally:
        if stores:
            try:
                with get_session_factory()() as session, session.begin():
                    actual_stores = session.scalars(select(Store).where(Store.id.in_(stores))).all()
                    require(len(actual_stores) == len(stores) and all(store.code == stores[store.id] and store.name == marker for store in actual_stores))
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
                                require(all(row[actor] in users for row in rows))
                        if table.name == "sales_quality_write_intents":
                            require(all(row["idempotency_key"].startswith("p9-" + nonce) for row in rows))
                    # All ownership proofs complete before any delete. Every delete
                    # selects one exact captured ID and its UUID-owned store.
                    for table in tables:
                        for identifier in sorted(expected[table.name]):
                            session.execute(delete(table).where(table.c.id == identifier, table.c.store_id.in_(stores)))
                    for identifier in sorted(users):
                        session.execute(delete(User).where(User.id == identifier, User.email.in_(emails)))
                    for identifier, code in stores.items():
                        session.execute(delete(Store).where(Store.id == identifier, Store.code == code, Store.name == marker))
                result["cleanup"] = "Only individual exact captured UUID-owned fixture records removed"
                print("Cleaned only individually captured UUID-owned synthetic records.", flush=True)
            except Exception as error:  # noqa: BLE001 - uncertainty means retain, never force cleanup
                result["cleanup"] = "INCOMPLETE: uncertain fixture records retained; " + type(error).__name__
                print("Cleanup ownership proof failed; fixtures retained for review.", file=sys.stderr, flush=True)
                outcome = 1
        result["final_original_30_tables_match"] = snapshot() == original
        if not result["final_original_30_tables_match"]:
            outcome = 1
        result["success"] = outcome == 0
        atomic_json(evidence, result)
        print("Evidence:", evidence.name, flush=True)
        close_database()
    return outcome


if __name__ == "__main__":
    raise SystemExit(main())
