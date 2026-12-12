"""Real Redis/Celery experiment execution, with a database-fenced lease."""

import logging
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

from celery.exceptions import MaxRetriesExceededError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_database_engine, get_session_factory
from app.models import (
    MLEvaluationResult,
    MLModelVersion,
    MLTrainingRun,
    Role,
    Store,
    StoreMembership,
    User,
)
from app.models.common import utc_now
from app.services import ml
from app.workers.celery_app import celery_app

logger = logging.getLogger("smartstock")
STAGES = ("QUEUED", "VALIDATING", "PREPROCESSING", "TRAINING", "EVALUATING", "SAVING")


class JobAborted(RuntimeError):
    """A deadline, permission or lease boundary prevented further work."""


@contextmanager
def read_only_session():
    """Enforce extraction's read-only contract in MySQL, including ORM flushes.

    Session defaults are restored before returning this checked-out connection
    to the pool. Metadata/progress use separate ordinary write sessions.
    """
    connection = get_database_engine().connect()
    previous = None
    try:
        previous = connection.exec_driver_sql("SELECT @@session.transaction_read_only").scalar_one()
        connection.rollback()
        connection.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
        connection.commit()
        with Session(bind=connection, expire_on_commit=False) as session:
            yield session
    finally:
        try:
            connection.rollback()
            if previous is not None:
                connection.exec_driver_sql("SET SESSION TRANSACTION READ ONLY" if previous else "SET SESSION TRANSACTION READ WRITE")
                connection.commit()
        except Exception:
            connection.invalidate()
            raise
        finally:
            connection.close()


def require_actor(session, run):
    row = session.execute(select(User, Store, StoreMembership).join(
        StoreMembership, StoreMembership.user_id == User.id).join(
        Store, Store.id == StoreMembership.store_id).where(
        User.id == run.created_by_user_id, Store.id == run.store_id).execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise JobAborted("The initiating administrator no longer has an active membership.")
    user, store, membership = row
    if not user.is_active or not store.is_active or not membership.is_active or membership.role != Role.ADMIN:
        raise JobAborted("The initiating administrator no longer has an active ADMIN membership.")


def owned_run(session, run_id, claim_token):
    run = session.scalar(select(MLTrainingRun).where(MLTrainingRun.id == run_id).with_for_update().execution_options(populate_existing=True))
    if run is None or run.claim_token != claim_token or run.active_slot != 1 or run.status not in STAGES:
        raise JobAborted("The training lease is no longer owned by this task.")
    require_actor(session, run)
    return run


class Lease:
    """A DB heartbeat remains live even during a blocking CPU fit."""

    def __init__(self, connection, run_id, token):
        self.connection, self.run_id, self.token = connection, run_id, token
        self.settings = get_settings()
        self.started = time.monotonic()
        self.stop = threading.Event()
        self.lost = threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, name=f"ml-lease-{run_id}", daemon=True)

    def check(self):
        if time.monotonic() - self.started > self.settings.ml_job_timeout_seconds:
            raise JobAborted("The experiment exceeded its bounded execution window.")
        if self.lost.is_set():
            raise JobAborted("The worker lost its database lease or current administrator permission.")

    def _heartbeat(self):
        while not self.stop.wait(self.settings.ml_heartbeat_seconds):
            try:
                self.check()
                held = self.connection.execute(text("SELECT IS_USED_LOCK(:name) = CONNECTION_ID()"), {"name": ml.WORKER_LOCK}).scalar()
                if held != 1:
                    raise JobAborted("The worker execution lock was lost.")
                with get_session_factory()() as session:
                    run = owned_run(session, self.run_id, self.token)
                    run.heartbeat_at = utc_now()
                    session.commit()
            except Exception as error:  # noqa: BLE001 - signal the main fenced task, without logging secrets
                logger.error("ml_heartbeat_failed", extra={"run_id": self.run_id, "error_type": type(error).__name__})
                self.lost.set()
                return

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(timeout=10)
        # Do not return this connection to the pool while another thread uses it.
        if self.thread.is_alive():
            self.connection.invalidate()

    def progress(self, stage):
        self.check()
        if stage not in STAGES[1:]:
            raise JobAborted("The pipeline reported an unsupported progress stage.")
        with get_session_factory()() as session:
            run = owned_run(session, self.run_id, self.token)
            if STAGES.index(stage) < STAGES.index(run.status):
                raise JobAborted("The pipeline attempted to move its progress backwards.")
            if stage != run.status:
                ml.append_stage(run, stage)
            run.heartbeat_at = utc_now()
            session.commit()


def fail_run(run_id, task_id, token, summary):
    try:
        with get_session_factory()() as session:
            run = session.scalar(select(MLTrainingRun).where(MLTrainingRun.id == run_id).with_for_update())
            if (run is None or run.task_id != task_id or run.status not in STAGES
                    or (token is not None and run.claim_token != token)
                    or (token is None and run.claim_token is not None)):
                return
            ml.append_stage(run, "FAILED")
            run.error_summary = summary[:500]
            run.completed_at = utc_now()
            run.active_slot = None
            if run.started_at:
                run.runtime_seconds = max(0.0, (run.completed_at - run.started_at).total_seconds())
            session.commit()
    except Exception as error:  # noqa: BLE001 - stale recovery is available after infrastructure returns
        logger.error("ml_failure_record_unavailable", extra={"run_id": run_id, "error_type": type(error).__name__})


def execute_training(run_id, task_id):
    """Task arguments identify durable server state; they grant no store authority."""
    token = None
    started = time.perf_counter()
    lock_connection = None
    acquired = False
    try:
        # Validate the envelope before taking the global lock. Redeliveries of
        # claimed/terminal work cannot start another CPU experiment.
        with get_session_factory()() as session:
            run = session.get(MLTrainingRun, run_id)
            if run is None or run.task_id != task_id or run.status != "QUEUED" or run.claim_token is not None:
                return {"run_id": run_id, "status": "IGNORED"}
            envelope_type, envelope_store_id = run.dataset_type, run.store_id
        lock_connection = get_database_engine().connect()
        acquired = lock_connection.execute(text("SELECT GET_LOCK(:name, 0)"), {"name": ml.WORKER_LOCK}).scalar() == 1
        if not acquired:
            return {"run_id": run_id, "status": "BUSY"}
        with get_session_factory()() as session:
            if envelope_type == "reviewed_sales":
                from app.ml.reviewed_data import lock_catalog

                store = session.scalar(select(Store).where(Store.id == envelope_store_id).with_for_update().execution_options(populate_existing=True))
                if store is None or not store.is_active:
                    raise JobAborted("The reviewed experiment's store is unavailable.")
                lock_catalog(session, envelope_store_id)
            run = session.scalar(select(MLTrainingRun).where(MLTrainingRun.id == run_id).with_for_update())
            if run is None or run.task_id != task_id or run.status != "QUEUED" or run.claim_token is not None:
                return {"run_id": run_id, "status": "IGNORED"}
            require_actor(session, run)
            dataset_type, store_id = run.dataset_type, run.store_id
            fingerprint, configuration = run.dataset_fingerprint, dict(run.configuration)
            reviewed_dataset_id = None
            if dataset_type == "reviewed_sales":
                from app.ml.reviewed_runtime import dataset_identity, validate_execution

                reviewed_dataset_id, reviewed_hash = dataset_identity(run.dataset_snapshot)
                if reviewed_hash != fingerprint:
                    raise JobAborted("The reviewed experiment's pinned dataset hash is inconsistent.")
                validate_execution(session, run, reviewed_dataset_id, fingerprint)
            token = uuid4().hex
            run.claim_token = token
            run.started_at = run.heartbeat_at = utc_now()
            ml.append_stage(run, "VALIDATING")
            session.commit()
        with Lease(lock_connection, run_id, token) as lease:
            from app.ml.data import dataset_manifest
            from app.ml.pipeline import run_pipeline

            with read_only_session() as readonly:
                reviewed_options = {"reviewed_dataset_id": reviewed_dataset_id} if dataset_type == "reviewed_sales" else {}
                before = dataset_manifest(dataset_type, store_id, session=readonly, settings=get_settings(), **reviewed_options)
                if before.get("fingerprint") != fingerprint or not before["eligibility"]["can_train"]:
                    raise JobAborted("The dataset changed or became ineligible after this request was queued.")
            with read_only_session() as readonly:
                pipeline_options = dict(reviewed_options)
                if dataset_type == "reviewed_sales":
                    from app.ml.reviewed_runtime import publication_guard

                    pipeline_options["publication_guard"] = lambda: publication_guard(
                        store_id, run_id, token, reviewed_dataset_id, fingerprint,
                    )
                result = run_pipeline(dataset_type, store_id, config=configuration, fingerprint=fingerprint,
                                      run_id=str(run_id), progress=lease.progress, session=readonly, settings=get_settings(), **pipeline_options)
                # The adapter only reads. Reject an accidental ORM write rather
                # than allowing a future pipeline edit to mutate business data.
                if readonly.new or readonly.dirty or readonly.deleted:
                    raise JobAborted("Training attempted a forbidden operational-data write.")
            lease.check()
            # A NEW transaction is essential: MySQL repeatable-read on the
            # extraction transaction would hide data changed during the fit.
            with read_only_session() as readonly:
                after = dataset_manifest(dataset_type, store_id, session=readonly, settings=get_settings(), **reviewed_options)
                if after.get("fingerprint") != fingerprint:
                    raise JobAborted("The source snapshot changed during training; the generated experiment was not registered.")
            if len(result.get("comparisons", [])) > 5000 or len(ml.canonical(result)) > ml.MAX_RESULT_BYTES:
                raise JobAborted("The experiment exceeded its bounded evaluation metadata limit.")
            with get_session_factory()() as session:
                if dataset_type == "reviewed_sales":
                    from app.ml.reviewed_data import lock_catalog

                    store = session.scalar(select(Store).where(Store.id == store_id).with_for_update().execution_options(populate_existing=True))
                    if store is None or not store.is_active:
                        raise JobAborted("The reviewed experiment's store is unavailable.")
                    lock_catalog(session, store_id)
                run = owned_run(session, run_id, token)
                if dataset_type == "reviewed_sales":
                    from app.ml.reviewed_runtime import validate_execution

                    validate_execution(session, run, reviewed_dataset_id, fingerprint)
                lease.check()
                artifact = ml.verified_artifact(run, result["artifact_manifest"])
                if result.get("dataset", {}).get("fingerprint") != fingerprint:
                    raise JobAborted("The pipeline result does not match the immutable source snapshot.")
                if (dataset_type == "reviewed_sales"
                        and result.get("dataset", {}).get("provenance") != (run.dataset_snapshot or {}).get("provenance")):
                    raise JobAborted("The pipeline result changed the pinned reviewed dataset provenance.")
                model = MLModelVersion(store_id=store_id, training_run_id=run_id, dataset_type=dataset_type,
                    granularity="public benchmark store_nbr + family + date" if dataset_type == "favorita" else "authenticated current store + product/SKU + local date",
                    format=artifact["format"], artifact_reference=artifact["artifact_ref"], artifact_checksum=artifact["manifest_sha256"],
                    model_reference=artifact.get("model_ref"), model_checksum=artifact.get("model_sha256"),
                    features=artifact["features"], encoders=artifact["encoders"], hyperparameters=artifact["hyperparameters"],
                    dependency_versions=artifact["dependency_versions"], metrics=result["metrics"],
                    selected_candidate=result["selection"]["candidate"], runtime_seconds=float(result["runtime_seconds"]),
                    activation_state="EXPERIMENTAL_NOT_ACTIVATED")
                session.add_all([model, MLEvaluationResult(store_id=store_id, training_run_id=run_id,
                    result={key: value for key, value in result.items() if key != "artifact_manifest"})])
                ml.append_stage(run, "COMPLETED")
                run.active_slot = None
                run.completed_at = run.heartbeat_at = utc_now()
                run.runtime_seconds = time.perf_counter() - started
                run.selected_candidate = result["selection"]["candidate"]
                run.selection_reason = result["selection"]["reason"][:500]
                run.dataset_snapshot = result["dataset"]
                run.result_summary = {"quality": result["quality"], "splits": result["splits"], "warnings": result.get("warnings", [])}
                session.commit()
                logger.info("ml_training_completed", extra={"run_id": run_id})
        return {"run_id": run_id, "status": "COMPLETED"}
    except Exception as error:  # noqa: BLE001 - task failure is persisted, never a sensitive Celery traceback
        from app.ml.data import DatasetError

        safe = str(error) if isinstance(error, (JobAborted, DatasetError, ml.MLInvalid)) else "The experiment failed safely. No model was activated; review worker availability and retry using a new intended request."
        logger.error("ml_training_failed", extra={"run_id": run_id, "error_type": type(error).__name__})
        fail_run(run_id, task_id, token, safe)
        return {"run_id": run_id, "status": "FAILED"}
    finally:
        if lock_connection is not None:
            try:
                if acquired:
                    lock_connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ml.WORKER_LOCK})
            except Exception as error:  # noqa: BLE001 - disconnect releases the MySQL-owned lock
                logger.error("ml_worker_lock_release_failed", extra={"error_type": type(error).__name__})
                lock_connection.invalidate()
            finally:
                lock_connection.close()


@celery_app.task(bind=True, name="smartstock.ml.train_model", acks_late=True, reject_on_worker_lost=False, max_retries=3)
def train_model_task(self, run_id):
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0:
        return {"status": "IGNORED"}
    result = execute_training(run_id, self.request.id)
    if result["status"] == "BUSY":
        try:
            # Same durable run/task; never a parallel replacement experiment.
            raise self.retry(countdown=2)
        except MaxRetriesExceededError:
            fail_run(run_id, self.request.id, None, "The exclusive training worker remained busy. Review the failed run and submit a new intended request.")
            return {"run_id": run_id, "status": "FAILED"}
    return result
