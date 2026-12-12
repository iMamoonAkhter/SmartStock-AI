"""Audited quality metadata, conservative overlaps, and disconnected previews.

Only the eight quality tables are written. Imported history, cash documents,
inventory and all ML paths are deliberately read-only here.
"""

import hashlib
import json
import re
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import (
    HistoricalSale,
    Product,
    Role,
    StockMovement,
    Store,
    StoreMembership,
    User,
)
from app.models.data_quality import (
    SalesDayCoverage,
    SalesDayCoverageEvent,
    SalesOverlapCase,
    SalesOverlapResolution,
    SalesQualityIntent,
    SalesSource,
    SalesSourceEvent,
    SalesTrainingPreview,
)
from app.models.pos import PosReturn, PosReturnItem, PosSale, PosSaleItem
from app.services import inventory
from app.services.auth import (
    AuthContext,
    InvalidCredentials,
    PermissionDenied,
    assert_role,
)

POS_SOURCE = "LIVE_SMARTSTOCK_POS"
MAX_FACTS = 5000
MAX_CASES = 1000
WARNINGS = [
    "OBSERVED_SALES are recorded gross units, not latent customer demand.",
    "Imports and POS are separate streams. Similar values are not proof of duplication.",
    "Returns remain separate on their return event date; they are never silently subtracted from training quantities.",
    "This preview is not connected to Phase 6 training or Phase 7 releases.",
]


class DataQualityError(ValueError):
    def __init__(self, message, *, code="DATA_QUALITY_INVALID", status_code=422):
        super().__init__(message)
        self.code, self.status_code = code, status_code


def _fail(message, code="DATA_QUALITY_INVALID", status=422):
    raise DataQualityError(message, code=code, status_code=status)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _qty(value):
    return format(Decimal(value), ".3f")


def _money(value):
    return format(Decimal(value), ".2f")


def _stamp(value):
    return value.replace(tzinfo=UTC).isoformat()


def _range(start, end):
    if start is None or end is None or start.year < 1000 or end == date.max or not 0 <= (end - start).days <= 30:
        _fail("Choose an ordered local date range of at most 31 days.", "RANGE_INVALID")
    return [start + timedelta(days=index) for index in range((end - start).days + 1)]


def _test_name(name):
    return bool(re.search(r"(?:^|[^A-Z0-9])(?:TEST(?:ING|DATA|[0-9]*)|DEMO[0-9]*|SYNTHETIC|BENCHMARK|FAVORITA)(?:$|[^A-Z0-9])", name, re.IGNORECASE))


def _limit(rows, maximum=MAX_FACTS):
    rows = list(rows)
    if len(rows) > maximum:
        _fail("This analysis exceeds its bounded size. Choose a smaller range or scope.", "ANALYSIS_LIMIT", 409)
    return rows


def _sources(session, store_id):
    return _limit(session.scalars(select(SalesSource).where(SalesSource.store_id == store_id).order_by(SalesSource.id).limit(101)), 100)


def _discovered(session, store_id):
    names = _limit(session.scalars(select(HistoricalSale.source_system).where(HistoricalSale.store_id == store_id).distinct().order_by(HistoricalSale.source_system).limit(101)), 100)
    result = [{"source_system": name, "source_kind": "IMPORTED_HISTORY", "classification": "TEST" if _test_name(name) else "UNVERIFIED", "registered": False} for name in names]
    if session.scalar(select(PosSale.id).where(PosSale.store_id == store_id).limit(1)) is not None:
        result.append({"source_system": POS_SOURCE, "source_kind": "POS_LIVE", "classification": "UNVERIFIED", "registered": False})
    return result


def _source_value(row):
    return {key: getattr(row, key) for key in (
        "id", "source_system", "source_kind", "label", "classification", "enabled",
        "required_daily", "scope", "invoice_namespace", "verification_reference", "version",
    )}


def _event_value(row):
    return {"id": row.id, "actor_user_id": row.actor_user_id, "action": row.action,
            "version": row.version, "reason": row.reason, "evidence": row.evidence,
            "snapshot": row.snapshot, "content_hash": row.content_hash, "created_at": _stamp(row.created_at)}


def _source_result(session, row):
    result = _source_value(row)
    conditions = (SalesSourceEvent.store_id == row.store_id, SalesSourceEvent.source_id == row.id)
    result.update(_event_tail(session, SalesSourceEvent, conditions, _event_value, f"/api/data-quality/sources/{row.id}/events"))
    return result


def _event_tail(session, model, conditions, serializer, path):
    total = session.scalar(select(func.count()).select_from(model).where(*conditions))
    rows = list(session.scalars(select(model).where(*conditions).order_by(model.version.desc()).limit(20)))
    return {"events": [serializer(item) for item in reversed(rows)], "events_total": total, "events_path": path}


def _event_page(session, model, conditions, serializer, page, page_size):
    total = session.scalar(select(func.count()).select_from(model).where(*conditions))
    rows = session.scalars(select(model).where(*conditions).order_by(model.version).offset((page - 1) * page_size).limit(page_size))
    return {"items": [serializer(item) for item in rows], "total": total, "page": page, "page_size": page_size}


def source_events(session, context, source_id, *, page=1, page_size=20):
    reader = assert_role(session, context, Role.ADMIN)
    row = session.scalar(select(SalesSource).where(SalesSource.store_id == reader.store.id, SalesSource.id == source_id))
    if row is None:
        _fail("Source not found.", "NOT_FOUND", 404)
    return _event_page(session, SalesSourceEvent, (SalesSourceEvent.store_id == reader.store.id, SalesSourceEvent.source_id == source_id), _event_value, page, page_size)


def _page(items, page, page_size):
    return {"items": items[(page - 1) * page_size:page * page_size], "total": len(items), "page": page, "page_size": page_size}


def list_sources(session, context, *, page=1, page_size=100):
    reader = assert_role(session, context, Role.ADMIN)
    sources = _sources(session, reader.store.id)
    result = _page([_source_result(session, row) for row in sources], page, page_size)
    known = {row.source_system for row in sources}
    result["discovered"] = [item for item in _discovered(session, reader.store.id) if item["source_system"] not in known]
    return result


def _write(session, context, payload, operation, callback):
    """Store first, then current auth; clear auth's RR snapshot before locking.

    Imports, inventory and POS already acquire the same store row. Once held,
    fresh reads cannot silently attest a concurrent committed source change.
    """
    digest = _hash({"operation": operation, "payload": payload.model_dump(mode="json", exclude={"idempotency_key"})})
    for attempt in range(3):
        try:
            reader = assert_role(session, context, Role.ADMIN)
            store_id, user_id = reader.store.id, reader.user.id
            session.rollback()
            inventory._lock_store(session, store_id)
            user = session.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
            store = session.scalar(select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True))
            membership = session.scalar(select(StoreMembership).where(StoreMembership.user_id == user_id, StoreMembership.store_id == store_id).with_for_update().execution_options(populate_existing=True))
            if user is None or store is None or membership is None or not all((user.is_active, store.is_active, membership.is_active)):
                raise InvalidCredentials("Invalid authentication credentials.")
            if membership.role != Role.ADMIN:
                raise PermissionDenied("You do not have permission to perform this action.")
            reader = AuthContext(user=user, store=store, membership=membership)
            intent = session.scalar(select(SalesQualityIntent).where(SalesQualityIntent.store_id == store.id, SalesQualityIntent.idempotency_key == payload.idempotency_key))
            if intent is not None:
                if intent.payload_hash != digest or intent.operation != operation:
                    _fail("This operation key was already used with different content.", "IDEMPOTENCY_CONFLICT", 409)
                result = intent.result
                session.commit()
                return result, True
            result = callback(reader)
            session.add(SalesQualityIntent(store_id=store.id, actor_user_id=user.id, idempotency_key=payload.idempotency_key, operation=operation, payload_hash=digest, result=result))
            session.commit()
            return result, False
        except OperationalError as error:
            session.rollback()
            if getattr(error.orig, "args", (None,))[0] not in {1205, 1213}:
                raise
            if attempt == 2:
                _fail("Review is busy. Retry the same operation key and content.", "TRANSACTION_BUSY", 503)
        except IntegrityError:
            session.rollback()
            _fail("Review conflicts with existing audit evidence. Refresh and review again.", "TRANSACTION_CONFLICT", 409)
        except Exception:
            session.rollback()
            raise
    raise RuntimeError("Unreachable transaction attempt")


def _record_event(session, model, row, reader, payload, snapshot, action, *, source=False):
    values = {"store_id": reader.store.id, "actor_user_id": reader.user.id, "version": row.version,
              "action": action, "reason": payload.reason, "evidence": snapshot.get("evidence", {}),
              "snapshot": snapshot, "content_hash": _hash(snapshot)}
    values["source_id" if source else "coverage_id"] = row.id
    event = model(**values)
    session.add(event)
    session.flush()
    session.refresh(event)


def _validate_source(payload, source_kind, source_system):
    if source_kind == "POS_LIVE" and source_system != POS_SOURCE:
        _fail("The existing POS channel has the stable identity LIVE_SMARTSTOCK_POS.")
    if source_kind == "IMPORTED_HISTORY" and source_system == POS_SOURCE:
        _fail("The live POS identity cannot label an imported feed.")
    if source_kind == "POS_LIVE" and payload.invoice_namespace != "UNMAPPED":
        _fail("Only an external imported feed can declare a receipt namespace mapping.")
    if _test_name(f"{source_system} {payload.label}") and payload.classification == "VERIFIED_REAL":
        _fail("A test/demo/benchmark source cannot be promoted to genuine retail history.", "TEST_SOURCE")


def create_source(session, context, payload):
    def operation(reader):
        _validate_source(payload, payload.source_kind, payload.source_system)
        if len(_sources(session, reader.store.id)) >= 100:
            _fail("The current store source limit has been reached.", "ANALYSIS_LIMIT", 409)
        if session.scalar(select(SalesSource.id).where(SalesSource.store_id == reader.store.id, SalesSource.source_system == payload.source_system)):
            _fail("This source is already registered.", "SOURCE_EXISTS", 409)
        row = SalesSource(store_id=reader.store.id, actor_user_id=reader.user.id, version=1,
                          **payload.model_dump(exclude={"idempotency_key", "reason"}))
        session.add(row)
        session.flush()
        _record_event(session, SalesSourceEvent, row, reader, payload, {**_source_value(row), "evidence": {"verification_reference": row.verification_reference}}, "CREATE", source=True)
        return _source_result(session, row)
    return _write(session, context, payload, "source:create", operation)


def update_source(session, context, source_id, payload):
    def operation(reader):
        row = session.scalar(select(SalesSource).where(SalesSource.id == source_id, SalesSource.store_id == reader.store.id).with_for_update())
        if row is None:
            _fail("Source not found.", "NOT_FOUND", 404)
        if row.version != payload.expected_version:
            _fail("The source policy has changed. Refresh before reviewing.", "VERSION_CONFLICT", 409)
        previous = _source_value(row)
        _validate_source(payload, row.source_kind, row.source_system)
        for name, value in payload.model_dump(exclude={"idempotency_key", "reason", "expected_version"}).items():
            setattr(row, name, value)
        row.version += 1
        row.actor_user_id = reader.user.id
        _record_event(session, SalesSourceEvent, row, reader, payload, {**_source_value(row), "previous_state": previous, "evidence": {"verification_reference": row.verification_reference}}, "UPDATE", source=True)
        return _source_result(session, row)
    return _write(session, context, payload, f"source:{source_id}:update", operation)


def _collect(session, reader, start, end):
    _range(start, end)
    sid = reader.store.id
    imports = _limit(session.scalars(select(HistoricalSale).where(HistoricalSale.store_id == sid, HistoricalSale.sale_date.between(start, end)).order_by(HistoricalSale.id).limit(MAX_FACTS + 1)))
    pos = _limit(session.execute(select(PosSaleItem, PosSale).join(PosSale, (PosSale.id == PosSaleItem.sale_id) & (PosSale.store_id == PosSaleItem.store_id)).where(PosSale.store_id == sid, PosSale.business_date.between(start, end)).order_by(PosSaleItem.id).limit(MAX_FACTS + 1)))
    returns = _limit(session.execute(select(PosReturnItem, PosReturn).join(PosReturn, (PosReturn.id == PosReturnItem.return_id) & (PosReturn.store_id == PosReturnItem.store_id)).where(PosReturn.store_id == sid, PosReturn.business_date.between(start, end)).order_by(PosReturnItem.id).limit(MAX_FACTS + 1)))
    if len(imports) + len(pos) + len(returns) > MAX_FACTS:
        _fail("Choose a smaller range: at most 5000 source facts can be reviewed.", "ANALYSIS_LIMIT", 409)
    products = _limit(session.scalars(select(Product).where(Product.store_id == sid).order_by(Product.id).limit(101)), 100)
    zone = inventory.store_zone(reader.store)
    utc_start = datetime.combine(start, time.min, zone).astimezone(UTC).replace(tzinfo=None)
    utc_end = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(UTC).replace(tzinfo=None)
    movements = _limit(session.scalars(select(StockMovement).where(StockMovement.store_id == sid, StockMovement.created_at >= utc_start, StockMovement.created_at < utc_end).order_by(StockMovement.id).limit(MAX_FACTS + 1)))
    first = dict(session.execute(select(StockMovement.product_id, func.min(StockMovement.created_at)).where(StockMovement.store_id == sid).group_by(StockMovement.product_id)).all())
    sources = _sources(session, sid)
    cases = _limit(session.scalars(select(SalesOverlapCase).where(SalesOverlapCase.store_id == sid, SalesOverlapCase.local_date.between(start, end)).order_by(SalesOverlapCase.id).limit(MAX_CASES + 1)), MAX_CASES)
    case_ids = [row.id for row in cases]
    resolutions = _limit(session.scalars(select(SalesOverlapResolution).where(SalesOverlapResolution.store_id == sid, SalesOverlapResolution.case_id.in_(case_ids)).order_by(SalesOverlapResolution.id).limit(5001))) if case_ids else []
    latest = {row.case_id: row for row in resolutions}
    data = {"imports": imports, "pos": pos, "returns": returns, "products": products, "movements": movements,
            "first": first, "sources": sources, "cases": cases, "resolutions": resolutions, "latest": latest,
            "start": start, "end": end, "store_id": sid, "timezone": reader.store.timezone}
    data["candidates"] = _candidates(data)
    policy = {"sources": [_source_value(row) for row in sources], "resolutions": [{"case_id": row.case_id, "version": row.version, "decision": row.decision, "hash": row.content_hash} for row in resolutions]}
    data["policy_fingerprint"] = _hash(policy)
    data["source_fingerprint"] = _hash({
        "store_id": sid, "timezone": reader.store.timezone, "date_from": start.isoformat(), "date_to": end.isoformat(),
        "imports": [{"id": row.id, "product_id": row.product_id, "date": row.sale_date.isoformat(), "source": row.source_system, "source_kind": row.source_kind, "invoice": row.invoice_number, "line": row.line_number, "quantity": _qty(row.quantity), "unit_price": _money(row.unit_price), "discount": _money(row.discount), "value_hash": row.value_hash, "import_id": row.dataset_import_id} for row in imports],
        "pos": [{"id": row.id, "sale_id": sale.id, "date": sale.business_date.isoformat(), "receipt": sale.receipt_number, "product_id": row.product_id, "sku": row.sku, "quantity": _qty(row.quantity), "price": _money(row.unit_price), "total": _money(row.line_total)} for row, sale in pos],
        "returns": [{"id": row.id, "return_id": ret.id, "date": ret.business_date.isoformat(), "sale_item_id": row.sale_item_id, "quantity": _qty(row.quantity), "refund": _money(row.refund_amount), "restock": row.restock, "condition": row.item_condition} for row, ret in returns],
        "products": [{"id": row.id, "sku": row.sku, "barcode": row.barcode, "active": row.is_active, "unit": row.unit} for row in products],
        "movements": [{"id": row.id, "product_id": row.product_id, "kind": row.movement_type, "quantity": _qty(row.quantity_change), "at": _stamp(row.created_at), "batch_id": row.batch_id} for row in movements],
        "tracking_start": {str(key): _stamp(value) for key, value in first.items()}, "policy": policy,
        "candidate_keys": [row["case_id"] for row in data["candidates"]],
    })
    return data


def _candidates(data):
    by_key = defaultdict(list)
    for item, sale in data["pos"]:
        by_key[(item.product_id, sale.business_date)].append((item, sale))
    registry = {row.source_system: row for row in data["sources"]}
    persisted = {row.case_key: row for row in data["cases"]}
    products = {row.id: row for row in data["products"]}
    result = []
    for imported in data["imports"]:
        for item, sale in by_key[(imported.product_id, imported.sale_date)]:
            key = _hash({"store_id": data["store_id"], "historical_sale_id": imported.id, "pos_item_id": item.id})
            registered = registry.get(imported.source_system)
            mapped = bool(registered and registered.invoice_namespace == "SMARTSTOCK_RECEIPT" and registered.verification_reference and imported.invoice_number == sale.receipt_number and imported.line_number == str(item.position))
            saved = persisted.get(key)
            resolution = data["latest"].get(saved.id) if saved else None
            result.append({"case_id": key, "persisted": saved is not None, "local_date": imported.sale_date.isoformat(),
                           "product_id": imported.product_id, "sku": products[imported.product_id].sku,
                           "category": "EXPLICIT_RECEIPT_MAPPING" if mapped else "POSSIBLE_MATCH",
                           "confidence_basis": "Reviewed receipt namespace and exact receipt/line mapping; ADMIN still must decide." if mapped else "Same product and local day only; quantity and price are supporting evidence, never proof.",
                           "same_quantity": imported.quantity == item.quantity, "same_unit_price": imported.unit_price == item.unit_price,
                           "version": saved.version if saved else 0, "status": saved.status if saved else "OPEN",
                           "imported": {"id": imported.id, "source_system": imported.source_system, "invoice_number": imported.invoice_number, "line_number": imported.line_number, "quantity": _qty(imported.quantity), "unit_price": _money(imported.unit_price), "dataset_import_id": imported.dataset_import_id},
                           "pos": {"sale_id": sale.id, "item_id": item.id, "receipt_number": sale.receipt_number, "position": item.position, "quantity": _qty(item.quantity), "unit_price": _money(item.unit_price)},
                           "resolution": None if resolution is None else {"id": resolution.id, "decision": resolution.decision, "reason": resolution.reason, "evidence_reference": resolution.evidence_reference, "version": resolution.version, "actor_user_id": resolution.actor_user_id, "created_at": _stamp(resolution.created_at)},
                           "events": []})
            if len(result) > MAX_CASES:
                _fail("More than 1000 possible overlaps exist. Choose a smaller date range.", "ANALYSIS_LIMIT", 409)
    return sorted(result, key=lambda row: (row["local_date"], row["case_id"]))


def _check_fingerprint(data, expected):
    if data["source_fingerprint"] != expected:
        _fail("Source facts or policy changed. Refresh the analysis and explicitly review again.", "SOURCE_STALE", 409)


def _day(session, reader, local_date, data=None, *, events=True):
    data = data or _collect(session, reader, local_date, local_date)
    # A day fingerprint is always exactly that local day, not the surrounding list range.
    if data["start"] != local_date or data["end"] != local_date:
        data = _collect(session, reader, local_date, local_date)
    row = session.scalar(select(SalesDayCoverage).where(SalesDayCoverage.store_id == reader.store.id, SalesDayCoverage.local_date == local_date))
    unresolved = sum(item["status"] != "RESOLVED" for item in data["candidates"])
    status = row.status if row else "UNKNOWN"
    stale = bool(row and row.source_fingerprint != data["source_fingerprint"])
    effective = "STALE" if stale else "CONFLICT" if unresolved else status
    warnings = []
    if stale:
        warnings.append("Prior evidence is stale: source facts, product identity, stock context or source policy changed. Re-review is required.")
    if effective != "VERIFIED_COMPLETE":
        warnings.append("Missing or incomplete coverage is not zero-sales evidence.")
    if row and row.evidence.get("store_open") is False:
        warnings.append("Closed store day is not an open zero-demand observation.")
    result = {"local_date": local_date.isoformat(), "status": status, "effective_status": effective, "version": row.version if row else 0,
              "source_fingerprint": data["source_fingerprint"], "reviewed_fingerprint": row.source_fingerprint if row else None,
              "policy_fingerprint": data["policy_fingerprint"], "evidence": row.evidence if row else None, "events": [],
              "products": [{"id": item.id, "sku": item.sku, "name": item.name, "is_active": item.is_active} for item in data["products"]],
              "observed": {"imported_units": _qty(sum((item.quantity for item in data["imports"]), Decimal(0))), "pos_units": _qty(sum((item.quantity for item, _ in data["pos"]), Decimal(0))), "return_units": _qty(sum((item.quantity for item, _ in data["returns"]), Decimal(0)))},
              "unresolved_overlaps": unresolved, "warnings": warnings}
    if row and events:
        result.update(_event_tail(session, SalesDayCoverageEvent,
                                 (SalesDayCoverageEvent.store_id == reader.store.id, SalesDayCoverageEvent.coverage_id == row.id),
                                 _event_value, f"/api/data-quality/days/{local_date}/events"))
    elif not row:
        result.update(events_total=0, events_path=f"/api/data-quality/days/{local_date}/events")
    return result


def get_day(session, context, local_date):
    return _day(session, assert_role(session, context, Role.ADMIN), local_date)


def list_days(session, context, *, date_from, date_to, page=1, page_size=20):
    reader = assert_role(session, context, Role.ADMIN)
    return _page([_day(session, reader, day, events=False) for day in _range(date_from, date_to)], page, page_size)


def day_events(session, context, local_date, *, page=1, page_size=20):
    reader = assert_role(session, context, Role.ADMIN)
    row = session.scalar(select(SalesDayCoverage).where(SalesDayCoverage.store_id == reader.store.id, SalesDayCoverage.local_date == local_date))
    if row is None:
        _fail("Day review not found.", "NOT_FOUND", 404)
    return _event_page(session, SalesDayCoverageEvent, (SalesDayCoverageEvent.store_id == reader.store.id, SalesDayCoverageEvent.coverage_id == row.id), _event_value, page, page_size)


def _validate_complete(session, reader, local_date, payload, data):
    if local_date >= inventory.local_date(reader.store):
        _fail("Current partial and future store-local days cannot be verified complete.", "DAY_NOT_CLOSED", 409)
    if any(item["status"] != "RESOLVED" for item in data["candidates"]):
        _fail("Resolve potential overlapping facts before verifying full coverage.", "UNRESOLVED_OVERLAP", 409)
    sources = {row.id: row for row in data["sources"]}
    registered = {row.source_system for row in data["sources"]}
    if any(item["source_system"] not in registered for item in _discovered(session, reader.store.id)):
        _fail("Register every observed source before attesting all-source coverage.", "SOURCE_UNREGISTERED", 409)
    expected = {item.source_id for item in payload.expected_sources}
    required = {row.id for row in data["sources"] if row.enabled and row.required_daily}
    observed = {row.source_system for row in data["imports"]} | ({POS_SOURCE} if data["pos"] or data["returns"] else set())
    required |= {row.id for row in data["sources"] if row.source_system in observed}
    if not payload.all_required_sources_accounted or payload.known_interruptions:
        _fail("Missing sources or interruptions require UNKNOWN or INCOMPLETE coverage.", "COVERAGE_INCOMPLETE")
    if not required or not expected.issuperset(required):
        _fail("Evidence must account for every required and observed source.", "COVERAGE_INCOMPLETE")
    for evidence in payload.expected_sources:
        source = sources.get(evidence.source_id)
        if source is None:
            _fail("Source not found.", "NOT_FOUND", 404)
        if not source.enabled or source.classification == "UNVERIFIED" or source.scope != evidence.scope:
            _fail("Source identity and reviewed register scope must be verified and enabled.", "SOURCE_UNVERIFIED")
        if not evidence.verified or evidence.missing or len(evidence.close_reference.strip()) < 3 or evidence.covered_from is None or evidence.covered_to is None or not evidence.covered_from <= local_date <= evidence.covered_to:
            _fail("Every expected source requires explicit verified full-day export/register-close evidence.", "COVERAGE_INCOMPLETE")
    if not payload.store_open and len(payload.closure_reference.strip()) < 3:
        _fail("A closed day requires an explicit closure evidence reference.", "CLOSURE_EVIDENCE_REQUIRED")
    if not payload.store_open and (data["imports"] or data["pos"]):
        _fail("A closed-day assertion conflicts with recorded sales. Review the source facts first.", "CLOSED_DAY_CONFLICT", 409)


def review_day(session, context, local_date, payload):
    def operation(reader):
        data = _collect(session, reader, local_date, local_date)
        _check_fingerprint(data, payload.source_fingerprint)
        row = session.scalar(select(SalesDayCoverage).where(SalesDayCoverage.store_id == reader.store.id, SalesDayCoverage.local_date == local_date).with_for_update())
        if (row.version if row else 0) != payload.expected_version:
            _fail("Another reviewer changed this day. Refresh before reviewing.", "VERSION_CONFLICT", 409)
        previous = None if row is None else {"status": row.status, "version": row.version, "source_fingerprint": row.source_fingerprint, "evidence": row.evidence}
        for evidence in payload.expected_sources:
            if evidence.source_id not in {item.id for item in data["sources"]}:
                _fail("Source not found.", "NOT_FOUND", 404)
        if any(key not in {item.id for item in data["products"]} for key in payload.applicable_product_ids):
            _fail("Product not found.", "NOT_FOUND", 404)
        if payload.status == "VERIFIED_COMPLETE":
            _validate_complete(session, reader, local_date, payload, data)
        evidence = payload.model_dump(mode="json", exclude={"idempotency_key", "reason", "expected_version", "source_fingerprint", "status"})
        if row is None:
            row = SalesDayCoverage(store_id=reader.store.id, local_date=local_date, version=0)
            session.add(row)
        row.version += 1
        row.status, row.actor_user_id = payload.status, reader.user.id
        row.source_fingerprint, row.policy_fingerprint, row.evidence = data["source_fingerprint"], data["policy_fingerprint"], evidence
        session.flush()
        snapshot = {"local_date": local_date.isoformat(), "status": row.status, "version": row.version, "source_fingerprint": row.source_fingerprint, "policy_fingerprint": row.policy_fingerprint, "evidence": evidence, "previous_state": previous}
        _record_event(session, SalesDayCoverageEvent, row, reader, payload, snapshot, "REVIEW")
        return _day(session, reader, local_date, data)
    return _write(session, context, payload, f"day:{local_date}:review", operation)


def reopen_day(session, context, local_date, payload):
    def operation(reader):
        data = _collect(session, reader, local_date, local_date)
        _check_fingerprint(data, payload.source_fingerprint)
        row = session.scalar(select(SalesDayCoverage).where(SalesDayCoverage.store_id == reader.store.id, SalesDayCoverage.local_date == local_date).with_for_update())
        if row is None:
            _fail("Day review not found.", "NOT_FOUND", 404)
        if row.version != payload.expected_version:
            _fail("Another reviewer changed this day. Refresh before reopening.", "VERSION_CONFLICT", 409)
        previous = {"status": row.status, "version": row.version, "source_fingerprint": row.source_fingerprint, "evidence": row.evidence}
        row.version += 1
        row.status, row.actor_user_id = "REOPENED", reader.user.id
        row.source_fingerprint, row.policy_fingerprint = data["source_fingerprint"], data["policy_fingerprint"]
        snapshot = {"local_date": local_date.isoformat(), "status": row.status, "version": row.version, "source_fingerprint": row.source_fingerprint, "evidence": row.evidence, "previous_state": previous}
        _record_event(session, SalesDayCoverageEvent, row, reader, payload, snapshot, "REOPEN")
        return _day(session, reader, local_date, data)
    return _write(session, context, payload, f"day:{local_date}:reopen", operation)


def list_overlaps(session, context, *, date_from, date_to, page=1, page_size=20, status=None):
    reader = assert_role(session, context, Role.ADMIN)
    data = _collect(session, reader, date_from, date_to)
    items = data["candidates"]
    if status is not None:
        items = [row for row in items if row["status"] == status]
    result = _page(items, page, page_size)
    result.update(source_fingerprint=data["source_fingerprint"], policy_fingerprint=data["policy_fingerprint"])
    return result


def _case_detail(session, reader, case_key):
    row = session.scalar(select(SalesOverlapCase).where(SalesOverlapCase.store_id == reader.store.id, SalesOverlapCase.case_key == case_key))
    if row is None:
        _fail("Overlap case not found. Run the explicit scan to persist a candidate before review.", "NOT_FOUND", 404)
    data = _collect(session, reader, row.local_date, row.local_date)
    result = next((item.copy() for item in data["candidates"] if item["case_id"] == case_key), None)
    if result is None:
        _fail("The candidate source identity changed; inspect its immutable audit evidence.", "SOURCE_STALE", 409)
    result.update(_event_tail(session, SalesOverlapResolution,
                             (SalesOverlapResolution.store_id == reader.store.id, SalesOverlapResolution.case_id == row.id),
                             _resolution_event, f"/api/data-quality/overlaps/{case_key}/events"))
    result["source_fingerprint"] = data["source_fingerprint"]
    result["policy_fingerprint"] = data["policy_fingerprint"]
    return result


def get_overlap(session, context, case_key):
    return _case_detail(session, assert_role(session, context, Role.ADMIN), case_key)


def _resolution_event(item):
    return {"id": item.id, "actor_user_id": item.actor_user_id, "version": item.version,
            "action": "RESOLVE", "reason": item.reason, "evidence": {"reference": item.evidence_reference},
            "snapshot": item.snapshot, "content_hash": item.content_hash, "created_at": _stamp(item.created_at)}


def overlap_events(session, context, case_key, *, page=1, page_size=20):
    reader = assert_role(session, context, Role.ADMIN)
    row = session.scalar(select(SalesOverlapCase).where(SalesOverlapCase.store_id == reader.store.id, SalesOverlapCase.case_key == case_key))
    if row is None:
        _fail("Overlap case not found. Run the explicit scan to persist a candidate before review.", "NOT_FOUND", 404)
    return _event_page(session, SalesOverlapResolution, (SalesOverlapResolution.store_id == reader.store.id, SalesOverlapResolution.case_id == row.id), _resolution_event, page, page_size)


def scan_overlaps(session, context, payload):
    def operation(reader):
        data = _collect(session, reader, payload.date_from, payload.date_to)
        _check_fingerprint(data, payload.source_fingerprint)
        created = 0
        for item in data["candidates"]:
            if item["persisted"]:
                continue
            session.add(SalesOverlapCase(store_id=reader.store.id, case_key=item["case_id"],
                                        historical_sale_id=item["imported"]["id"], pos_item_id=item["pos"]["item_id"],
                                        product_id=item["product_id"], local_date=date.fromisoformat(item["local_date"]),
                                        actor_user_id=reader.user.id, category=item["category"], status="OPEN", version=1,
                                        evidence={"candidate": item, "scan_reason": payload.reason, "source_fingerprint": data["source_fingerprint"]}))
            created += 1
        session.flush()
        current = _collect(session, reader, payload.date_from, payload.date_to)
        return {"created": created, "total": len(current["candidates"]), "cases": current["candidates"], "source_fingerprint": current["source_fingerprint"]}
    return _write(session, context, payload, "overlaps:scan", operation)


def resolve_overlap(session, context, case_key, payload):
    def operation(reader):
        row = session.scalar(select(SalesOverlapCase).where(SalesOverlapCase.store_id == reader.store.id, SalesOverlapCase.case_key == case_key).with_for_update())
        if row is None:
            _fail("Overlap case not found.", "NOT_FOUND", 404)
        if row.version != payload.expected_version:
            _fail("Another reviewer changed this overlap. Refresh before deciding.", "VERSION_CONFLICT", 409)
        data = _collect(session, reader, row.local_date, row.local_date)
        _check_fingerprint(data, payload.source_fingerprint)
        candidate = next((item for item in data["candidates"] if item["case_id"] == case_key), None)
        if candidate is None:
            _fail("Candidate facts changed. Scan and review again.", "SOURCE_STALE", 409)
        row.version += 1
        row.status = "RESOLVED"
        snapshot = {"case_id": case_key, "version": row.version, "decision": payload.decision,
                    "reason": payload.reason, "evidence_reference": payload.evidence_reference,
                    "candidate": candidate, "source_fingerprint": data["source_fingerprint"]}
        resolution = SalesOverlapResolution(store_id=reader.store.id, case_id=row.id, actor_user_id=reader.user.id,
                                            version=row.version, decision=payload.decision, reason=payload.reason,
                                            evidence_reference=payload.evidence_reference, snapshot=snapshot, content_hash=_hash(snapshot))
        session.add(resolution)
        session.flush()
        session.refresh(resolution)
        return _case_detail(session, reader, case_key)
    return _write(session, context, payload, f"overlap:{case_key}:resolve", operation)


def reconciliation(session, context, *, date_from, date_to):
    reader = assert_role(session, context, Role.ADMIN)
    data = _collect(session, reader, date_from, date_to)
    days = [_day(session, reader, day, events=False) for day in _range(date_from, date_to)]
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "timezone": reader.store.timezone,
            "source_fingerprint": data["source_fingerprint"], "policy_fingerprint": data["policy_fingerprint"],
            "imported": {"gross_units": _qty(sum((row.quantity for row in data["imports"]), Decimal(0))), "line_count": len(data["imports"])},
            "pos": {"gross_units": _qty(sum((row.quantity for row, _ in data["pos"]), Decimal(0))), "line_count": len(data["pos"]),
                    "return_units": _qty(sum((row.quantity for row, _ in data["returns"]), Decimal(0))), "refund_amount": _money(sum((row.refund_amount for row, _ in data["returns"]), Decimal(0)))},
            "overlaps": {"total": len(data["candidates"]), "unresolved": sum(row["status"] != "RESOLVED" for row in data["candidates"])},
            "days": days, "warnings": WARNINGS,
            "inclusion_policy": "No blended total is published. Choose explicit registered sources in the bounded training-readiness preview; reviewed exclusions remain transparent."}


def _coverage_fingerprint(days):
    return _hash([{key: row[key] for key in ("local_date", "version", "effective_status", "reviewed_fingerprint", "evidence")} for row in days])


def _exclusions(candidates):
    """Global fact exclusions, with graph contradictions refused explicitly.

    Pair-by-pair dedup is unsafe when two exports refer to one POS item. Every
    included fact is aggregated once by its immutable identity, and decisions
    requiring both include/exclude for one identity block the whole preview.
    """
    excluded, kept, reasons = set(), set(), defaultdict(list)
    parents = {}

    def find(identity):
        parents.setdefault(identity, identity)
        root = identity
        while parents[root] != root:
            root = parents[root]
        while parents[identity] != identity:
            following = parents[identity]
            parents[identity] = root
            identity = following
        return root

    def union(left, right):
        parents[find(left)] = find(right)

    unresolved = set()
    for item in candidates:
        left, right = ("IMPORT", item["imported"]["id"]), ("POS", item["pos"]["item_id"])
        if item["status"] != "RESOLVED" or item["resolution"] is None:
            unresolved.update((left, right))
            continue
        decision = item["resolution"]["decision"]
        if decision != "DISTINCT":
            union(left, right)
        remove = {left} if decision == "DUPLICATE_EXCLUDE_IMPORTED" else {right} if decision == "DUPLICATE_EXCLUDE_POS" else {left, right} if decision == "EXCLUDE_BOTH" else set()
        keep = {left, right} - remove
        excluded.update(remove)
        kept.update(keep)
        for identity in remove:
            reasons[identity].append({"case_id": item["case_id"], "decision": decision, "resolution_id": item["resolution"]["id"], "reason": item["resolution"]["reason"]})
    contradictory = kept & excluded
    components = defaultdict(set)
    for identity in parents:
        components[find(identity)].add(identity)
    for component in components.values():
        # A duplicate-connected graph represents one underlying observation.
        # Pairwise exclusions must not retain two exports of that same fact.
        retained = component - excluded
        if len(retained) > 1:
            contradictory.update(component)
    return excluded, unresolved, contradictory, reasons


def _stock_context(data, product_id, local_date):
    movements = [row for row in data["movements"] if row.product_id == product_id and inventory.local_date(type("StoreZone", (), {"timezone": data["timezone"]})(), row.created_at) == local_date]
    first = data["first"].get(product_id)
    return {"status": "PARTIAL" if movements else "UNKNOWN",
            "first_recorded_movement_at": _stamp(first) if first else None,
            "movement_count": len(movements),
            "damage_units": _qty(-sum((row.quantity_change for row in movements if row.movement_type == "DAMAGE"), Decimal(0))),
            "expiry_disposal_units": _qty(-sum((row.quantity_change for row in movements if row.movement_type == "EXPIRY_DISPOSAL"), Decimal(0))),
            "warnings": ["Ledger prehistory and exact historical opening stock are not established. Timestamped movements do not prove all-day in-stock or stockout coverage; no lost demand is reconstructed."]}


def _build_preview(session, reader, payload, data):
    dates = _range(payload.date_from, payload.date_to)
    if len(dates) * len(data["products"]) > 1000:
        _fail("Preview is limited to 1000 product/date observations. Choose a smaller range.", "ANALYSIS_LIMIT", 409)
    sources = {row.id: row for row in data["sources"]}
    if any(key not in sources for key in payload.source_ids):
        _fail("Source not found.", "NOT_FOUND", 404)
    selected = {sources[key].source_system for key in payload.source_ids}
    blockers = []
    if any(not sources[key].enabled or sources[key].classification != "VERIFIED_REAL" for key in payload.source_ids):
        blockers.append("SELECTED_SOURCE_UNVERIFIED_OR_TEST")
    excluded, unresolved, contradictory, reasons = _exclusions(data["candidates"])
    if unresolved:
        blockers.append("UNRESOLVED_OVERLAPS")
    if contradictory:
        blockers.append("CONTRADICTORY_OVERLAP_DECISIONS")
    day_values = [_day(session, reader, day, events=False) for day in dates]
    coverage = {row["local_date"]: row for row in day_values}
    facts = defaultdict(list)
    for row in data["imports"]:
        facts[(row.sale_date, row.product_id)].append({"kind": "IMPORT", "id": row.id, "source_system": row.source_system, "quantity": _qty(row.quantity), "unit_price": _money(row.unit_price), "dataset_import_id": row.dataset_import_id, "source_row_number": row.source_row_number, "invoice_number": row.invoice_number, "line_number": row.line_number, "source_kind": row.source_kind})
    for row, sale in data["pos"]:
        facts[(sale.business_date, row.product_id)].append({"kind": "POS", "id": row.id, "source_system": POS_SOURCE, "quantity": _qty(row.quantity), "unit_price": _money(row.unit_price), "sale_id": sale.id, "receipt_number": sale.receipt_number, "source_kind": "POS_LIVE", "sku_snapshot": row.sku})
    returns = defaultdict(Decimal)
    for row, ret in data["returns"]:
        returns[(ret.business_date, row.product_id)] += row.quantity
    rows = []
    for day in dates:
        coverage_day = coverage[day.isoformat()]
        complete = coverage_day["effective_status"] == "VERIFIED_COMPLETE"
        closed = bool(coverage_day["evidence"] and coverage_day["evidence"].get("store_open") is False)
        if not complete:
            blockers.append(f"COVERAGE_{coverage_day['effective_status']}:{day.isoformat()}")
        if closed:
            blockers.append(f"CLOSED_DAY:{day.isoformat()}")
        for product in data["products"]:
            lineage, row_exclusions, included = [], [], []
            ambiguous = False
            for fact in facts[(day, product.id)]:
                identity = fact["kind"], fact["id"]
                policy_excluded = fact["source_system"] not in selected
                is_excluded = identity in excluded or policy_excluded
                item = {**fact, "included": not is_excluded, "exclusion_reasons": ([{"reason": "Source not selected by explicit policy."}] if policy_excluded else []) + reasons.get(identity, [])}
                lineage.append(item)
                if is_excluded:
                    row_exclusions.append(item)
                else:
                    included.append(fact)
                    ambiguous |= identity in unresolved or identity in contradictory
            row_warnings = []
            multiple_import_namespaces = len({item["source_system"] for item in included if item["kind"] == "IMPORT"}) > 1
            if multiple_import_namespaces:
                row_warnings.append("Multiple retained imported namespaces cover this product/day. Their additivity has not been proven; choose an explicit single-source policy or obtain a separately reviewed import-to-import reconciliation workflow.")
                blockers.append(f"MULTIPLE_IMPORTED_NAMESPACES_REQUIRES_REVIEW:{day.isoformat()}:{product.id}")
            if ambiguous or contradictory or multiple_import_namespaces:
                quantity, kind = None, "UNKNOWN"
                row_warnings.append("Ambiguous or contradictory source facts are not summed.")
            elif included:
                quantity, kind = _qty(sum((Decimal(item["quantity"]) for item in included), Decimal(0))), "OBSERVED_SALES"
            elif complete and not closed and not facts[(day, product.id)] and product.id in coverage_day["evidence"].get("applicable_product_ids", []):
                quantity, kind = "0.000", "VERIFIED_ZERO"
            else:
                quantity, kind = None, "CLOSED" if closed else "UNKNOWN"
                if facts[(day, product.id)] and not included:
                    row_warnings.append("All recorded facts were explicitly excluded; exclusion is not proof of a true zero-sale day.")
                    blockers.append(f"EXCLUDED_OBSERVATIONS_NOT_ZERO:{day.isoformat()}:{product.id}")
                elif complete and not closed and not facts[(day, product.id)]:
                    row_warnings.append("Historical product applicability was not explicitly attested. Current catalog presence cannot supply a historical zero.")
                    blockers.append(f"HISTORICAL_PRODUCT_SCOPE_UNKNOWN:{day.isoformat()}:{product.id}")
            if not product.is_active:
                row_warnings.append("Product is inactive; current SKU is an identity display, not a historical catalog snapshot.")
            row_warnings.extend(coverage_day["warnings"])
            rows.append({"local_date": day.isoformat(), "store_id": reader.store.id, "product_id": product.id, "sku": product.sku,
                         "product_active": product.is_active, "quantity": quantity, "observed_kind": kind, "selected_sources": sorted(selected),
                         "source_lineage": lineage, "exclusions": row_exclusions, "coverage_status": coverage_day["effective_status"],
                         "pos_return_quantity": _qty(returns[(day, product.id)]), "stock_context": _stock_context(data, product.id, day), "warnings": row_warnings})
    if not data["products"]:
        blockers.append("NO_PRODUCTS")
    blockers = list(dict.fromkeys(blockers))
    return {"date_from": payload.date_from.isoformat(), "date_to": payload.date_to.isoformat(), "store_id": reader.store.id,
            "contract_version": "smartstock.observed-sales.v1", "target_kind": "OBSERVED_SALES", "returns_policy": "SEPARATE_RETURN_EVENT_DATE",
            "timezone": reader.store.timezone, "source_ids": payload.source_ids, "source_fingerprint": data["source_fingerprint"],
            "selected_source_policy": [_source_value(sources[key]) for key in payload.source_ids],
            "policy_fingerprint": data["policy_fingerprint"], "coverage_fingerprint": _coverage_fingerprint(day_values),
            "status": "INELIGIBLE" if any(item in blockers for item in ("SELECTED_SOURCE_UNVERIFIED_OR_TEST", "CONTRADICTORY_OVERLAP_DECISIONS", "NO_PRODUCTS")) else "REQUIRES_REVIEW" if blockers else "ELIGIBLE_PREVIEW_ONLY",
            "training_connected": False, "rows": rows, "blockers": blockers, "warnings": WARNINGS + ["Even a complete source-quality preview does not establish sufficient real continuous history, model eligibility, demand labels or production forecasting readiness."],
            "stale": False, "current_fingerprint": data["source_fingerprint"]}


def create_preview(session, context, payload):
    def operation(reader):
        data = _collect(session, reader, payload.date_from, payload.date_to)
        _check_fingerprint(data, payload.source_fingerprint)
        snapshot = _build_preview(session, reader, payload, data)
        checksum = _hash(snapshot)
        row = SalesTrainingPreview(store_id=reader.store.id, actor_user_id=reader.user.id, date_from=payload.date_from, date_to=payload.date_to,
                                   source_fingerprint=data["source_fingerprint"], policy_fingerprint=data["policy_fingerprint"], checksum=checksum, snapshot=snapshot)
        session.add(row)
        session.flush()
        session.refresh(row)
        snapshot = {**snapshot, "id": row.id, "created_at": _stamp(row.created_at), "checksum": checksum}
        row.snapshot = snapshot
        session.flush()
        return snapshot
    return _write(session, context, payload, "preview:create", operation)


def get_preview(session, context, preview_id):
    reader = assert_role(session, context, Role.ADMIN)
    row = session.scalar(select(SalesTrainingPreview).where(SalesTrainingPreview.id == preview_id, SalesTrainingPreview.store_id == reader.store.id))
    if row is None:
        _fail("Preview snapshot not found.", "NOT_FOUND", 404)
    data = _collect(session, reader, row.date_from, row.date_to)
    days = [_day(session, reader, day, events=False) for day in _range(row.date_from, row.date_to)]
    result = row.snapshot.copy()
    result["stale"] = row.source_fingerprint != data["source_fingerprint"] or row.snapshot["coverage_fingerprint"] != _coverage_fingerprint(days)
    result["current_fingerprint"] = data["source_fingerprint"]
    return result


def summary(session, context, *, date_from=None, date_to=None):
    reader = assert_role(session, context, Role.ADMIN)
    end = date_to or inventory.local_date(reader.store)
    start = date_from or end - timedelta(days=6)
    data = _collect(session, reader, start, end)
    days = [_day(session, reader, day, events=False) for day in _range(start, end)]
    discovered = _discovered(session, reader.store.id)
    registered = {row.source_system for row in data["sources"]}
    return {"date_from": start.isoformat(), "date_to": end.isoformat(), "counts": {
        "registered_sources": len(data["sources"]), "unverified_sources": sum(row.classification != "VERIFIED_REAL" for row in data["sources"]) + sum(row["source_system"] not in registered for row in discovered),
        "open_overlaps": sum(row["status"] != "RESOLVED" for row in data["candidates"]),
        "verified_days": sum(row["effective_status"] == "VERIFIED_COMPLETE" for row in days),
        "stale_days": sum(row["effective_status"] == "STALE" for row in days)}, "warnings": WARNINGS, "training_connected": False}
