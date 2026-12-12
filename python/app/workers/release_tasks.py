"""Real Celery refits serialized with the Phase 6 worker's MySQL CPU lock."""

import logging
import threading
import time
from dataclasses import asdict
from datetime import UTC
from uuid import uuid4

from celery.exceptions import MaxRetriesExceededError
from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.database import get_database_engine, get_session_factory
from app.models import MLModelRelease
from app.models.common import utc_now
from app.services import ml, serving
from app.services.auth import AuthContext
from app.workers.celery_app import celery_app
from app.workers.ml_tasks import JobAborted, read_only_session, require_actor

logger = logging.getLogger("smartstock")
ACTIVE = {"QUEUED", "REFITTING"}


def _owned(session, release_id, token):
    row = session.scalar(select(MLModelRelease).where(MLModelRelease.id == release_id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.claim_token != token or row.status not in ACTIVE or row.active_slot != 1:
        raise JobAborted("The release execution lease is no longer owned.")
    require_actor(session, row)
    return row


class ReleaseLease:
    def __init__(self, connection, release_id, token):
        self.connection, self.release_id, self.token = connection, release_id, token
        self.started = time.monotonic()
        self.stop, self.lost = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True, name=f"release-lease-{release_id}")

    def check(self):
        if self.lost.is_set() or time.monotonic() - self.started > get_settings().ml_job_timeout_seconds:
            raise JobAborted("The bounded release lease or execution deadline expired.")

    def _heartbeat(self):
        while not self.stop.wait(get_settings().ml_heartbeat_seconds):
            try:
                self.check()
                if self.connection.execute(text("SELECT IS_USED_LOCK(:name) = CONNECTION_ID()"), {"name": ml.WORKER_LOCK}).scalar() != 1:
                    raise JobAborted("The exclusive ML execution lock was lost.")
                with get_session_factory()() as session:
                    row = _owned(session, self.release_id, self.token)
                    row.heartbeat_at = utc_now()
                    session.commit()
            except Exception as error:  # noqa: BLE001 - never expose DB connection details
                logger.error("release_heartbeat_failed", extra={"error_type": type(error).__name__, "release_id": self.release_id})
                self.lost.set()
                return

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            self.connection.invalidate()


def fail_release(release_id, task_id, token, summary):
    try:
        with get_session_factory()() as session:
            row = session.scalar(select(MLModelRelease).where(MLModelRelease.id == release_id).with_for_update())
            if (row is None or row.task_id != task_id or row.status not in ACTIVE
                    or (token is not None and row.claim_token != token) or (token is None and row.claim_token is not None)):
                return
            row.status, row.active_slot, row.completed_at = "FAILED", None, utc_now()
            row.error_summary = summary[:500]
            row.stage_history = [*row.stage_history, {"stage": "FAILED", "at": ml.iso(row.completed_at)}]
            session.commit()
    except Exception as error:  # noqa: BLE001 - failed infrastructure can be recovered explicitly
        logger.error("release_failure_record_unavailable", extra={"error_type": type(error).__name__})


def execute_release(release_id, task_id):
    from app.ml.data import DatasetError
    from app.ml.serving import publish_release

    token, connection, acquired = None, None, False
    try:
        with get_session_factory()() as session:
            row = session.get(MLModelRelease, release_id)
            if row is None or row.task_id != task_id or row.status != "QUEUED" or row.claim_token is not None:
                return {"release_id": release_id, "status": "IGNORED"}
        connection = get_database_engine().connect()
        acquired = connection.execute(text("SELECT GET_LOCK(:name,0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        if not acquired:
            return {"release_id": release_id, "status": "BUSY"}
        with get_session_factory()() as session:
            row = session.scalar(select(MLModelRelease).where(MLModelRelease.id == release_id).with_for_update())
            if row.task_id != task_id or row.status != "QUEUED" or row.claim_token is not None:
                return {"release_id": release_id, "status": "IGNORED"}
            require_actor(session, row)
            token = uuid4().hex
            row.claim_token, row.status = token, "REFITTING"
            row.started_at = row.heartbeat_at = utc_now()
            row.stage_history = [*row.stage_history, {"stage": "REFITTING", "at": ml.iso(row.started_at)}]
            store_id, actor_id, version_id = row.store_id, row.created_by_user_id, row.source_version_id
            cutoff, as_of, fingerprint, catalog_hash = row.training_cutoff, row.as_of, row.dataset_fingerprint, row.catalog_fingerprint
            if row.policy != asdict(serving.release_policy()):
                raise JobAborted("The configured release policy changed after review; create a newly reviewed intent.")
            session.commit()
        with ReleaseLease(connection, release_id, token) as lease:
            with read_only_session() as readonly:
                # Membership is revalidated by the same authoritative service.
                from app.models import Store, StoreMembership, User
                admin = AuthContext(readonly.get(User, actor_id), readonly.get(Store, store_id),
                    readonly.scalar(select(StoreMembership).where(StoreMembership.store_id == store_id, StoreMembership.user_id == actor_id)))
                _, run, evaluation, manifest = serving._evaluated(readonly, admin, version_id)
                source, products, actual_catalog, _ = serving._validate_source(readonly, admin,
                    cutoff=cutoff, as_of=as_of.replace(tzinfo=UTC), fingerprint=fingerprint)
                if actual_catalog != catalog_hash or run.dataset_fingerprint != fingerprint:
                    raise JobAborted("The reviewed source/catalog changed while this release waited.")
                lease.check()
                result = publish_release(source, store_id=store_id, release_id=release_id,
                    source_version_id=version_id, source_run_id=run.id, source_manifest=manifest,
                    evaluation=evaluation, cutoff=cutoff, as_of_date=inventory_date(admin.store, as_of),
                    product_ids=[p.id for p in products], policy=serving.release_policy(), review_acknowledged=True, settings=get_settings())
                if readonly.new or readonly.dirty or readonly.deleted:
                    raise JobAborted("Release refitting attempted a forbidden operational-data write.")
            lease.check()
            with get_session_factory()() as session:
                serving._lock(session, store_id)
                row = _owned(session, release_id, token)
                # Current locking source reads cannot reuse the initial extraction snapshot.
                source = serving._source(session, store_id, current=True)
                _, latest_catalog = serving._catalog(session, store_id, current=True)
                if source.fingerprint != fingerprint or latest_catalog != catalog_hash:
                    raise JobAborted("The source/catalog changed during refitting; no release was made ready.")
                lease.check()
                row.artifact_reference, row.artifact_checksum = result["artifact_ref"], result["manifest_sha256"]
                row.qa = {"evaluation": result.get("qa", {}), "data": result.get("history_qa", {}), "warnings": WARN(result)}
                serving._verify_release(row)
                row.status, row.active_slot, row.completed_at = "READY", None, utc_now()
                row.heartbeat_at = row.completed_at
                row.stage_history = [*row.stage_history, {"stage": "READY", "at": ml.iso(row.completed_at)}]
                session.commit()
        return {"release_id": release_id, "status": "READY"}
    except Exception as error:  # noqa: BLE001 - persist safe failure, no Celery sensitive traceback
        safe = str(error) if isinstance(error, (DatasetError, JobAborted, ml.MLInvalid, ml.MLConflict)) else "Release refitting failed safely. Review worker availability and immutable source evidence."
        logger.error("model_release_failed", extra={"release_id": release_id, "error_type": type(error).__name__})
        fail_release(release_id, task_id, token, safe)
        return {"release_id": release_id, "status": "FAILED"}
    finally:
        if connection is not None:
            try:
                if acquired:
                    connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})
            except Exception as error:  # noqa: BLE001 - disconnect releases the owned named lock
                logger.error("release_worker_lock_failed", extra={"error_type": type(error).__name__})
                connection.invalidate()
            finally:
                connection.close()


def WARN(result):
    return list(result.get("qa", {}).get("warnings", []))


def inventory_date(store, instant):
    from app.services.inventory import store_zone
    return instant.replace(tzinfo=UTC).astimezone(store_zone(store)).date()


@celery_app.task(bind=True, name="smartstock.ml.release_model", acks_late=True, reject_on_worker_lost=False, max_retries=3)
def release_model_task(self, release_id):
    if isinstance(release_id, bool) or not isinstance(release_id, int) or release_id <= 0:
        return {"status": "IGNORED"}
    result = execute_release(release_id, self.request.id)
    if result["status"] == "BUSY":
        try:
            raise self.retry(countdown=2)
        except MaxRetriesExceededError:
            fail_release(release_id, self.request.id, None, "The exclusive ML worker remained busy; review and submit a new intended release.")
            return {"release_id": release_id, "status": "FAILED"}
    return result
