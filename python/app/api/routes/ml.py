"""Current-store ADMIN experiment APIs; model activation is intentionally absent."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.ml import DatasetType, TrainingRequest
from app.services import ml
from app.services.auth import AuthContext


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/ml", tags=["ML experiments"], dependencies=[Depends(no_store)])
AdminContext = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
RecordID = Annotated[int, Path(gt=0)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]
RunStatus = Literal["QUEUED", "VALIDATING", "PREPROCESSING", "TRAINING", "EVALUATING", "SAVING", "COMPLETED", "FAILED"]


@router.get("/datasets")
def dataset_sources(session: DatabaseSession, context: AdminContext):
    return ml.datasets(session, context)


@router.get("/datasets/eligibility")
def eligibility(session: DatabaseSession, context: AdminContext, dataset_type: DatasetType):
    return ml.manifest(session, context, dataset_type)


@router.post("/training-runs", status_code=202)
def queue_training(payload: TrainingRequest, session: DatabaseSession, context: AdminContext, response: Response):
    result, created = ml.create_run(session, context, payload)
    response.status_code = 202 if created else 200
    return result


@router.get("/training-runs")
def training_history(session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20,
                     status: Annotated[RunStatus | None, Query()] = None):
    return ml.history(session, context, page=page, page_size=page_size, status=status)


@router.post("/training-runs/recover-stale")
def recover_stale(session: DatabaseSession, context: AdminContext):
    return ml.recover_stale(session, context)


@router.get("/training-runs/{run_id}")
def training_detail(run_id: RecordID, session: DatabaseSession, context: AdminContext):
    return ml.get_run(session, context, run_id)


@router.get("/training-runs/{run_id}/metrics")
def training_metrics(run_id: RecordID, session: DatabaseSession, context: AdminContext):
    return ml.metrics(session, context, run_id)


@router.get("/training-runs/{run_id}/evaluation")
def training_evaluation(run_id: RecordID, session: DatabaseSession, context: AdminContext,
                        page: Page = 1, page_size: PageSize = 50, split: Literal["validation", "test"] | None = None):
    return ml.evaluation(session, context, run_id, page=page, page_size=page_size, split=split)


@router.get("/models")
def model_versions(session: DatabaseSession, context: AdminContext, page: Page = 1, page_size: PageSize = 20):
    return ml.models(session, context, page=page, page_size=page_size)


@router.get("/models/{version_id}")
def model_version(version_id: RecordID, session: DatabaseSession, context: AdminContext):
    return ml.get_model(session, context, version_id)
