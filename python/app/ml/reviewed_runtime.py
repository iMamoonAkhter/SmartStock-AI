"""Pinned reviewed-origin execution fences, independent of legacy adapters."""

from contextlib import contextmanager

from sqlalchemy import select

from app.core.database import get_session_factory
from app.ml.data import DatasetError
from app.models import Role, Store, StoreMembership, User


def dataset_identity(snapshot):
    provenance = (snapshot or {}).get("provenance", {})
    dataset_id = provenance.get("reviewed_dataset_id")
    manifest_hash = provenance.get("reviewed_manifest_hash")
    if (type(dataset_id) is not int or dataset_id <= 0 or not isinstance(manifest_hash, str)
            or len(manifest_hash) != 64 or any(character not in "0123456789abcdef" for character in manifest_hash)):
        raise DatasetError("The reviewed experiment has no valid pinned dataset identity and manifest hash.")
    return dataset_id, manifest_hash


def validate_execution(session, run, dataset_id, fingerprint):
    """Caller holds Store then Run; current actor and native link are mandatory."""
    from app.ml.reviewed_data import validate_reviewed_dataset
    from app.models.reviewed_datasets import ReviewedDatasetTrainingLink

    user = session.scalar(select(User).where(User.id == run.created_by_user_id).with_for_update().execution_options(populate_existing=True))
    membership = session.scalar(select(StoreMembership).where(
        StoreMembership.user_id == run.created_by_user_id, StoreMembership.store_id == run.store_id,
    ).with_for_update().execution_options(populate_existing=True))
    if user is None or membership is None or not user.is_active or not membership.is_active or membership.role != Role.ADMIN:
        raise DatasetError("The initiating administrator is no longer authorized for this reviewed experiment.")
    pinned_id, pinned_hash = dataset_identity(run.dataset_snapshot)
    if pinned_id != dataset_id or pinned_hash != fingerprint or run.dataset_fingerprint != fingerprint:
        raise DatasetError("The reviewed experiment no longer matches its immutable dataset identity.")
    link = session.scalar(select(ReviewedDatasetTrainingLink).where(
        ReviewedDatasetTrainingLink.store_id == run.store_id,
        ReviewedDatasetTrainingLink.training_run_id == run.id,
    ))
    if (link is None or link.dataset_id != dataset_id or link.manifest_hash != fingerprint
            or link.actor_user_id != run.created_by_user_id):
        raise DatasetError("The reviewed experiment's native approval lineage is missing or inconsistent.")
    verified = validate_reviewed_dataset(session, run.store_id, dataset_id, fingerprint, require_approved=True)
    if link.approved_version != verified["approved_version"]:
        raise DatasetError("The reviewed experiment no longer references its approved audit version.")
    return verified


@contextmanager
def publication_guard(store_id, run_id, claim_token, dataset_id, fingerprint):
    """Revalidate under Store-first locks through atomic artifact publication."""
    from app.ml.reviewed_data import lock_catalog
    from app.workers.ml_tasks import owned_run

    with get_session_factory()() as session:
        try:
            store = session.scalar(select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True))
            if store is None or not store.is_active:
                raise DatasetError("The reviewed experiment's store is unavailable.")
            lock_catalog(session, store_id)
            run = owned_run(session, run_id, claim_token)
            validate_execution(session, run, dataset_id, fingerprint)
            yield
            session.commit()
        except Exception:
            session.rollback()
            raise
