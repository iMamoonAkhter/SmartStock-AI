"""Cross-process CPU intent admission, shared by experiments and releases."""

from functools import wraps

from sqlalchemy import select, text

from app.core.database import get_database_engine, get_session_factory

ADMISSION_LOCK = "smartstock_ml_cpu_admission"


def serialized_cpu_admission(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        from app.services.ml import MLConflict
        with get_database_engine().connect() as connection:
            acquired = connection.execute(text("SELECT GET_LOCK(:name,3)"), {"name": ADMISSION_LOCK}).scalar() == 1
            if not acquired:
                raise MLConflict("Another administrator is admitting a CPU request. Review current state and retry the same intended request.")
            try:
                return function(*args, **kwargs)
            finally:
                # A disconnected connection releases its own MySQL named lock.
                connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": ADMISSION_LOCK})
    return guarded


def cpu_is_busy(session):
    """Fresh global metadata avoids auth's old repeatable-read snapshot.

    The caller holds ADMISSION_LOCK until its insert commits. Worker execution
    independently owns the existing Phase 6 named CPU lock throughout each fit.
    The caller transaction check also supports its own not-yet-committed rows.
    """
    from app.models import MLModelRelease, MLTrainingRun
    for model in (MLTrainingRun, MLModelRelease):
        if session.scalar(select(model.id).where(model.active_slot == 1).limit(1)) is not None:
            return True
    with get_session_factory()() as fresh:
        return any(fresh.scalar(select(model.id).where(model.active_slot == 1).limit(1)) is not None
                   for model in (MLTrainingRun, MLModelRelease))
