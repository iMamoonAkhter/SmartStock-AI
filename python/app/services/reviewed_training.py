"""Atomic admission of an explicitly approved reviewed-sales experiment.

The caller owns the existing cross-process CPU admission lock. Dataset lineage,
submission audit, run and frozen retry response commit together, before Redis.
Legacy historical-sales admission retains its independent existing contract.
"""

import hashlib
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.ml_admission import cpu_is_busy
from app.models import MLTrainingRun, Role, Store, StoreMembership, User
from app.models.common import utc_now
from app.services import ml
from app.services.auth import AuthContext, InvalidCredentials, PermissionDenied


def _locked_admin(session, user_id, store_id):
    # Primitive IDs were captured before rollback expires authentication models.
    session.rollback()
    store = session.scalar(select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True))
    user = session.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
    membership = session.scalar(select(StoreMembership).where(
        StoreMembership.user_id == user_id, StoreMembership.store_id == store_id,
    ).with_for_update().execution_options(populate_existing=True))
    if user is None or store is None or membership is None or not all((user.is_active, store.is_active, membership.is_active)):
        raise InvalidCredentials("Invalid authentication credentials.")
    if membership.role != Role.ADMIN:
        raise PermissionDenied("You do not have permission to perform this action.")
    return AuthContext(user=user, store=store, membership=membership)


def _publish(session, run_id, task_id):
    try:
        ml.publish_training_task(run_id, task_id)
    except Exception as error:  # noqa: BLE001 - preserve uncertain-delivery state, never log broker secrets
        ml.logger.error("reviewed_ml_queue_publish_failed", extra={"error_type": type(error).__name__, "run_id": run_id})
        session.rollback()
        current = session.scalar(select(MLTrainingRun).where(MLTrainingRun.id == run_id).with_for_update().execution_options(populate_existing=True))
        if current is not None and current.status == "QUEUED" and current.claim_token is None:
            ml.append_stage(current, "FAILED")
            current.active_slot = None
            current.completed_at = utc_now()
            current.error_summary = "The queue did not acknowledge this reviewed experiment. Inspect its persisted state; this intent is never automatically dispatched again."
            session.commit()
        raise ml.MLUnavailable("The training queue is unavailable. Inspect the original run and retry only the same intended request.") from None


def create_run(session, context, payload):
    from app.ml.pipeline import validated_config
    from app.services import reviewed_datasets

    user_id, store_id = context.user.id, context.store.id
    request_hash = hashlib.sha256(ml.canonical(payload.model_dump(exclude={"request_key"}, exclude_none=True))).hexdigest()
    for attempt in range(3):
        try:
            admin = _locked_admin(session, user_id, store_id)
            previous = reviewed_datasets.find_training_intent(session, admin, payload)
            if previous is not None:
                session.commit()
                return previous, False
            from app.ml.reviewed_data import lock_catalog

            lock_catalog(session, store_id)
            existing = session.scalar(select(MLTrainingRun).where(
                MLTrainingRun.store_id == store_id, MLTrainingRun.created_by_user_id == user_id,
                MLTrainingRun.request_key == payload.request_key,
            ).with_for_update().execution_options(populate_existing=True))
            if existing is not None:
                raise ml.MLConflict("This request key already belongs to another immutable training intent.")
            source = reviewed_datasets.training_manifest(session, admin, payload.reviewed_dataset_id)
            if source.get("fingerprint") != payload.data_fingerprint:
                raise ml.MLConflict("This approved dataset does not match the reviewed manifest hash. Refresh its detail before submitting.")
            if not source.get("available") or not source.get("eligibility", {}).get("can_train"):
                raise ml.MLInvalid("This reviewed dataset is not eligible for a seven-day evaluation.")
            if cpu_is_busy(session):
                raise ml.MLConflict("A CPU experiment or release is already queued or running. Inspect its durable state before retrying this intent.")
            config = validated_config({"preset": payload.preset, "horizon": payload.horizon})
            run = MLTrainingRun(
                store_id=store_id, created_by_user_id=user_id, dataset_type="reviewed_sales",
                dataset_fingerprint=payload.data_fingerprint, dataset_snapshot=source,
                configuration=config, request_key=payload.request_key, request_hash=request_hash,
                task_id=str(uuid4()), status="QUEUED", active_slot=1,
                stage_history=[{"stage": "QUEUED", "at": ml.iso(utc_now())}],
                result_summary={},
            )
            session.add(run)
            session.flush()
            session.refresh(run)
            reviewed_datasets.link_training_run(session, admin, payload.reviewed_dataset_id, run)
            result = ml.detail(session, run)
            reviewed_datasets.save_training_intent(session, admin, payload, result)
            run_id, task_id = run.id, run.task_id
            session.commit()
            break
        except OperationalError as error:
            session.rollback()
            if getattr(error.orig, "args", (None,))[0] not in {1205, 1213}:
                raise
            if attempt == 2:
                raise ml.MLUnavailable("Training admission is busy. Retry the same request key and content.") from None
        except IntegrityError:
            session.rollback()
            raise ml.MLConflict("This training admission conflicts with current audit or CPU state. Inspect history before retrying the same intent.") from None
        except Exception:
            session.rollback()
            raise
    else:
        raise RuntimeError("Unreachable admission attempt")
    _publish(session, run_id, task_id)
    return result, True
