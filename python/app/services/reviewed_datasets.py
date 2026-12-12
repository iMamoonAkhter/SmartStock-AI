"""Current-store approval and immutable reviewed-sales dataset metadata."""

from datetime import UTC, date

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.ml import reviewed_data as adapter
from app.ml.data import describe
from app.models import Product, Role, Store, StoreMembership, User
from app.models.common import utc_now
from app.models.data_quality import SalesDayCoverage
from app.models.reviewed_datasets import (
    ReviewedDataset,
    ReviewedDatasetBlock,
    ReviewedDatasetEvent,
    ReviewedDatasetProduct,
    ReviewedDatasetSource,
    ReviewedDatasetTrainingLink,
    ReviewedDatasetWriteIntent,
)
from app.services import data_quality, inventory
from app.services.auth import (
    AuthContext,
    InvalidCredentials,
    PermissionDenied,
    assert_role,
)


def _time(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


def _find(session, context, dataset_id, *, lock=False):
    query = select(ReviewedDataset).where(ReviewedDataset.id == dataset_id, ReviewedDataset.store_id == context.store.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(query)
    if row is None:
        adapter.fail("Reviewed dataset not found.", "NOT_FOUND", 404)
    return row


def lock_current_admin(session, context):
    """Capture IDs before rollback; match the existing store-first lock order."""
    reader = assert_role(session, context, Role.ADMIN)
    user_id, store_id = reader.user.id, reader.store.id
    session.rollback()
    inventory._lock_store(session, store_id)
    user = session.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
    store = session.scalar(select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True))
    membership = session.scalar(select(StoreMembership).where(StoreMembership.user_id == user_id, StoreMembership.store_id == store_id).with_for_update().execution_options(populate_existing=True))
    if user is None or store is None or membership is None or not all((user.is_active, store.is_active, membership.is_active)):
        raise InvalidCredentials("Invalid authentication credentials.")
    if membership.role != Role.ADMIN:
        raise PermissionDenied("You do not have permission to perform this action.")
    return AuthContext(user=user, store=store, membership=membership)


def _intent(session, context, key, operation, digest):
    row = session.scalar(select(ReviewedDatasetWriteIntent).where(
        ReviewedDatasetWriteIntent.store_id == context.store.id,
        ReviewedDatasetWriteIntent.actor_user_id == context.user.id,
        ReviewedDatasetWriteIntent.idempotency_key == key).with_for_update().execution_options(populate_existing=True))
    if row and (row.operation != operation or row.payload_hash != digest):
        adapter.fail("This actor/store operation key already identifies different content.", "IDEMPOTENCY_CONFLICT", 409)
    return row


def _save_intent(session, context, key, operation, digest, result):
    session.add(ReviewedDatasetWriteIntent(store_id=context.store.id, actor_user_id=context.user.id,
        idempotency_key=key, operation=operation, payload_hash=digest, result=result))


def _write(session, context, payload, operation, callback):
    hashed = adapter.digest({"operation": operation, "payload": payload.model_dump(mode="json", exclude={"idempotency_key"})})
    for attempt in range(3):
        try:
            admin = lock_current_admin(session, context)
            previous = _intent(session, admin, payload.idempotency_key, operation, hashed)
            if previous is not None:
                result = previous.result
                session.commit()
                return result, True
            adapter.lock_catalog(session, admin.store.id)
            result = callback(admin)
            _save_intent(session, admin, payload.idempotency_key, operation, hashed, result)
            session.commit()
            return result, False
        except OperationalError as error:
            session.rollback()
            if getattr(error.orig, "args", (None,))[0] not in {1205, 1213}:
                raise
            if attempt == 2:
                adapter.fail("Review admission is busy. Retry the same operation key and content.", "TRANSACTION_BUSY", 503)
        except IntegrityError:
            session.rollback()
            adapter.fail("The dataset operation conflicts with current audit evidence.", "TRANSACTION_CONFLICT", 409)
        except Exception:
            session.rollback()
            raise
    raise RuntimeError("Unreachable reviewed transaction attempt")


def _event_value(row):
    return {"id": row.id, "actor_user_id": row.actor_user_id, "action": row.action, "version": row.version,
        "reason": row.reason, "evidence": {"reference": row.evidence_reference}, "snapshot": row.snapshot,
        "content_hash": row.content_hash, "created_at": _time(row.created_at)}


def _event(session, context, row, action, reason, evidence_reference, snapshot):
    event = ReviewedDatasetEvent(store_id=context.store.id, dataset_id=row.id, actor_user_id=context.user.id,
        version=row.version, action=action, reason=reason, evidence_reference=evidence_reference,
        snapshot=snapshot, content_hash=adapter.digest(snapshot))
    session.add(event)
    session.flush()
    session.refresh(event)
    return event


def _fresh_reasons(session, context, row, blocks):
    """Bounded fingerprint checks for display; training performs full assembly."""
    reasons = []
    native = {item.id: item for item in session.scalars(select(Product).where(
        Product.store_id == context.store.id, Product.id.in_([item["product_id"] for item in row.snapshot["products"]])))}
    current_products = []
    for saved in row.snapshot["products"]:
        product = native.get(saved["product_id"])
        if product is None:
            reasons.append("PRODUCT_IDENTITY_CHANGED")
            continue
        current_products.append({**saved, "sku": product.sku, "unit": product.unit,
            "name": product.name, "barcode": product.barcode, "is_active": product.is_active})
    if adapter.digest(current_products) != row.catalog_fingerprint:
        reasons.append("PRODUCT_IDENTITY_CHANGED")
    if context.store.timezone != row.timezone:
        reasons.append("STORE_TIMEZONE_CHANGED")
    coverage = {item.local_date.isoformat(): item for item in session.scalars(select(SalesDayCoverage).where(
        SalesDayCoverage.store_id == context.store.id, SalesDayCoverage.local_date.between(row.date_from, row.date_to)))}
    for block in blocks:
        try:
            current = data_quality._collect(session, context, date.fromisoformat(block["date_from"]), date.fromisoformat(block["date_to"]))
        except data_quality.DataQualityError:
            reasons.append("SOURCE_ANALYSIS_CHANGED")
            continue
        if current["source_fingerprint"] != block["source_fingerprint"] or current["policy_fingerprint"] != block["policy_fingerprint"]:
            reasons.append("SOURCE_OR_POLICY_CHANGED")
        for day in block.get("day_reviews", []):
            now = coverage.get(day["local_date"])
            if ((now.id if now else None) != day["coverage_id"] or (now.version if now else 0) != day["coverage_version"]
                    or (now.source_fingerprint if now else None) != day["reviewed_fingerprint"]
                    or (now.evidence if now else None) != day["evidence"]):
                reasons.append("COVERAGE_REVIEW_CHANGED")
    return list(dict.fromkeys(reasons))


def _detail(session, context, row, *, check_fresh=True):
    row, blocks = adapter._stored(session, context.store.id, row.id)
    core = row.snapshot
    registry = {item.id: item for item in data_quality._sources(session, context.store.id)}
    genuine = all(
        saved["id"] in registry and registry[saved["id"]].enabled
        and registry[saved["id"]].classification == "VERIFIED_REAL"
        and not data_quality._test_name(registry[saved["id"]].source_system + " " + registry[saved["id"]].label)
        for saved in core["sources"]
    )
    blockers = list(core["blockers"])
    eligibility = dict(core["eligibility"])
    if not genuine:
        if not any(item["code"] == "SOURCE_NOT_GENUINE" for item in blockers):
            blockers.append(adapter.blocker("SOURCE_NOT_GENUINE", "Current selected source policy is not genuine verified retail history. TEST and UNVERIFIED sources cannot train."))
        eligibility.update(can_train=False, reason="Current selected sources must be enabled VERIFIED_REAL retail history; TEST/UNVERIFIED cannot train.")
    reasons = _fresh_reasons(session, context, row, blocks) if check_fresh else []
    audit = list(session.scalars(select(ReviewedDatasetEvent).where(ReviewedDatasetEvent.store_id == row.store_id,
        ReviewedDatasetEvent.dataset_id == row.id).order_by(ReviewedDatasetEvent.version.desc()).limit(20)))
    total = session.scalar(select(func.count()).select_from(ReviewedDatasetEvent).where(
        ReviewedDatasetEvent.store_id == row.store_id, ReviewedDatasetEvent.dataset_id == row.id))
    approval = session.scalar(select(ReviewedDatasetEvent).where(ReviewedDatasetEvent.store_id == row.store_id,
        ReviewedDatasetEvent.dataset_id == row.id, ReviewedDatasetEvent.action == "APPROVE").order_by(ReviewedDatasetEvent.version.desc()).limit(1))
    can_train = row.status == "APPROVED" and not reasons and genuine and eligibility["can_train"] and not blockers
    return {"id": row.id, "store_id": row.store_id, "dataset_type": adapter.ORIGIN,
        "provenance_label": adapter.LABEL, "status": row.status, "effective_status": "STALE" if reasons else row.status if genuine else "INELIGIBLE",
        "version": row.version, "manifest_hash": row.manifest_hash, "data_fingerprint": row.manifest_hash,
        "source_fingerprint": row.source_fingerprint, "catalog_fingerprint": row.catalog_fingerprint,
        "date_from": row.date_from.isoformat(), "date_to": row.date_to.isoformat(), "timezone": row.timezone,
        "created_at": _time(row.created_at), "approved_at": _time(row.approved_at), "created_by_user_id": row.actor_user_id,
        "products": core["products"], "sources": core["sources"], "counts": core["counts"],
        "eligibility": eligibility, "evaluation_windows": core["evaluation_windows"],
        "blockers": blockers[:100], "blockers_total": len(blockers), "blockers_truncated": len(blockers) > 100,
        "warnings": core["warnings"], "stale": bool(reasons), "stale_reasons": reasons,
        "can_approve": row.status == "AWAITING_APPROVAL" and not reasons and genuine and not blockers, "can_train": can_train,
        "approval": None if approval is None else {"id": approval.id, "version": approval.version,
            "actor_user_id": approval.actor_user_id, "reason": approval.reason, "evidence_reference": approval.evidence_reference,
            "created_at": _time(approval.created_at)}, "release_support": adapter.RELEASE_SUPPORT,
        "events": [_event_value(item) for item in reversed(audit)], "events_total": total,
        "events_path": f"/api/ml/reviewed-datasets/{row.id}/events",
        "blocks": [{key: block[key] for key in ("position", "date_from", "date_to", "block_hash", "raw_fact_count")} | {"cells": len(block["rows"])} for block in blocks]}


def assess(session, context, payload):
    def operation(admin):
        selection = payload.model_dump(mode="json", exclude={"idempotency_key", "reason"})
        assembly = adapter.assemble_reviewed(session, admin.store, selection)
        core = {key: value for key, value in assembly.items() if key not in {"blocks", "manifest_hash"}}
        row = ReviewedDataset(store_id=admin.store.id, actor_user_id=admin.user.id,
            date_from=payload.date_from, date_to=payload.date_to, timezone=admin.store.timezone,
            status="INELIGIBLE" if core["blockers"] else "AWAITING_APPROVAL", version=1,
            manifest_hash=assembly["manifest_hash"], source_fingerprint=core["source_fingerprint"],
            catalog_fingerprint=core["catalog_fingerprint"], selection=selection, snapshot=core)
        # Publication is fenced by the held store row, a second complete source
        # extraction, and exact equality rather than a best-effort partial block.
        if adapter.assemble_reviewed(session, admin.store, selection)["manifest_hash"] != row.manifest_hash:
            adapter.fail("Source evidence changed during assessment. Nothing was published.", "DATASET_STALE", 409)
        session.add(row)
        session.flush()
        session.refresh(row)
        for item in core["sources"]:
            session.add(ReviewedDatasetSource(dataset_id=row.id, store_id=row.store_id,
                source_id=item["id"], source_version=item["version"], snapshot=item))
        for item in core["products"]:
            session.add(ReviewedDatasetProduct(dataset_id=row.id, store_id=row.store_id,
                product_id=item["product_id"], sku=item["sku"], unit=item["unit"],
                identity_evidence_reference=item["identity_evidence_reference"], snapshot=item))
        for block in assembly["blocks"]:
            session.add(ReviewedDatasetBlock(dataset_id=row.id, store_id=row.store_id,
                position=block["position"], date_from=date.fromisoformat(block["date_from"]), date_to=date.fromisoformat(block["date_to"]),
                block_hash=block["block_hash"], source_fingerprint=block["source_fingerprint"],
                policy_fingerprint=block["policy_fingerprint"], coverage_fingerprint=block["coverage_fingerprint"],
                raw_fact_count=block["raw_fact_count"], snapshot=block))
        session.flush()
        _event(session, admin, row, "ASSESS", payload.reason, "", {"status": row.status,
            "manifest_hash": row.manifest_hash, "counts": core["counts"], "blockers_total": len(core["blockers"])})
        return _detail(session, admin, row, check_fresh=False)
    return _write(session, context, payload, "dataset:assess", operation)


def approve(session, context, dataset_id, payload):
    def operation(admin):
        row = _find(session, admin, dataset_id, lock=True)
        if row.version != payload.expected_version:
            adapter.fail("Another administrator changed this dataset audit version.", "VERSION_CONFLICT", 409)
        if row.status != "AWAITING_APPROVAL":
            adapter.fail("Only an eligible immutable assessment awaiting approval can be approved.", "DATASET_INELIGIBLE")
        if not payload.review_acknowledged or not payload.unit_identity_acknowledged:
            adapter.fail("Explicit source-quality and historical unit/identity acknowledgement are required.", "APPROVAL_ACKNOWLEDGEMENT_REQUIRED")
        adapter.validate_reviewed_dataset(session, admin.store.id, row.id, payload.manifest_hash, require_approved=False)
        row.status, row.version, row.approved_at = "APPROVED", row.version + 1, utc_now()
        session.flush()
        session.refresh(row)
        _event(session, admin, row, "APPROVE", payload.reason, payload.evidence_reference,
            {"status": row.status, "manifest_hash": row.manifest_hash, "approved_version": row.version,
             "review_acknowledged": True, "unit_identity_acknowledged": True,
             "products": row.snapshot["products"]})
        return _detail(session, admin, row, check_fresh=False)
    return _write(session, context, payload, f"dataset:{dataset_id}:approve", operation)


def get_dataset(session, context, dataset_id):
    admin = assert_role(session, context, Role.ADMIN)
    return _detail(session, admin, _find(session, admin, dataset_id))


def list_datasets(session, context, *, page=1, page_size=20, status=None):
    admin = assert_role(session, context, Role.ADMIN)
    conditions = [ReviewedDataset.store_id == admin.store.id]
    if status:
        conditions.append(ReviewedDataset.status == status)
    total = session.scalar(select(func.count()).select_from(ReviewedDataset).where(*conditions))
    rows = session.scalars(select(ReviewedDataset).where(*conditions).order_by(ReviewedDataset.id.desc()).offset((page - 1) * page_size).limit(page_size))
    return {"items": [_detail(session, admin, row) for row in rows], "total": total, "page": page, "page_size": page_size}


def lineage(session, context, dataset_id, *, page=1, page_size=50, product_id=None, date_from=None, date_to=None, state="ALL"):
    admin = assert_role(session, context, Role.ADMIN)
    row = _find(session, admin, dataset_id)
    _, blocks = adapter._stored(session, admin.store.id, row.id)
    if date_from and date_to and date_from > date_to:
        adapter.fail("Choose an ordered lineage date range.", "RANGE_INVALID")
    if product_id and product_id not in {item["product_id"] for item in row.snapshot["products"]}:
        adapter.fail("Product not found in this dataset.", "NOT_FOUND", 404)
    items = [cell for block in blocks for cell in block["rows"] if
        (product_id is None or cell["product_id"] == product_id) and
        (date_from is None or cell["local_date"] >= date_from.isoformat()) and
        (date_to is None or cell["local_date"] <= date_to.isoformat()) and
        (state == "ALL" or cell["blockers"])]
    return {"items": items[(page - 1) * page_size:page * page_size], "total": len(items), "page": page, "page_size": page_size}


def events(session, context, dataset_id, *, page=1, page_size=20):
    admin = assert_role(session, context, Role.ADMIN)
    _find(session, admin, dataset_id)
    conditions = (ReviewedDatasetEvent.store_id == admin.store.id, ReviewedDatasetEvent.dataset_id == dataset_id)
    total = session.scalar(select(func.count()).select_from(ReviewedDatasetEvent).where(*conditions))
    rows = session.scalars(select(ReviewedDatasetEvent).where(*conditions).order_by(ReviewedDatasetEvent.version).offset((page - 1) * page_size).limit(page_size))
    return {"items": [_event_value(row) for row in rows], "total": total, "page": page, "page_size": page_size}


def training_manifest(session, context, dataset_id):
    admin = assert_role(session, context, Role.ADMIN)
    return describe(adapter.load_reviewed_dataset(admin.store.id, dataset_id, session))


def _training_hash(payload):
    return adapter.digest({"operation": "training:submit", "payload": payload.model_dump(mode="json", exclude_none=True, exclude={"request_key"})})


def find_training_intent(session, context, payload):
    intent = _intent(session, context, payload.request_key, "training:submit", _training_hash(payload))
    return intent.result if intent is not None else None


def save_training_intent(session, context, payload, result):
    _save_intent(session, context, payload.request_key, "training:submit", _training_hash(payload), result)


def link_training_run(session, context, dataset_id, run):
    """Caller owns store-first admission; this helper never commits."""
    row = _find(session, context, dataset_id, lock=True)
    current = adapter.validate_reviewed_dataset(session, context.store.id, row.id, run.dataset_fingerprint)
    if run.store_id != row.store_id or run.dataset_type != adapter.ORIGIN or run.created_by_user_id != context.user.id:
        adapter.fail("The training run does not belong to this approved dataset scope.", "MANIFEST_CONFLICT", 409)
    session.add(ReviewedDatasetTrainingLink(dataset_id=row.id, store_id=row.store_id,
        training_run_id=run.id, actor_user_id=context.user.id, approved_version=current["approved_version"], manifest_hash=row.manifest_hash))
    row.version += 1
    _event(session, context, row, "TRAIN_SUBMIT", "Separate explicit reviewed-sales evaluation request", "",
        {"training_run_id": run.id, "manifest_hash": row.manifest_hash, "approved_version": current["approved_version"], "request_key": run.request_key})
