"""Operational estimates are current-store ADMIN-only and never stock writes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.dependencies import DatabaseSession, require_role
from app.api.routes.ml import no_store
from app.models import Role
from app.schemas.serving import (
    ActivationRequest,
    ForecastRequest,
    ReleaseRequest,
    ReorderRequest,
)
from app.services import serving
from app.services.auth import AuthContext

router = APIRouter(tags=["Reviewed forecasts"], dependencies=[Depends(no_store)])
Admin = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
ID = Annotated[int, Path(gt=0)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.get("/ml/models/active")
def active(session: DatabaseSession, context: Admin):
    return serving.active_model(session, context)


@router.post("/ml/models/{version_id}/release", status_code=202)
def create_release(version_id: ID, payload: ReleaseRequest, session: DatabaseSession, context: Admin, response: Response):
    result, created = serving.create_release(session, context, version_id, payload)
    response.status_code = 202 if created else 200
    return result


@router.get("/ml/releases")
def releases(session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return serving.releases(session, context, page=page, page_size=page_size)


@router.post("/ml/releases/recover-stale")
def recover_releases(session: DatabaseSession, context: Admin):
    return serving.recover_releases(session, context)


@router.get("/ml/releases/{release_id}")
def release(release_id: ID, session: DatabaseSession, context: Admin):
    return serving.get_release(session, context, release_id)


@router.post("/ml/releases/{release_id}/activate")
def activate(release_id: ID, payload: ActivationRequest, session: DatabaseSession, context: Admin):
    return serving.change_activation(session, context, release_id, payload, activate=True)


@router.post("/ml/releases/{release_id}/deactivate")
def deactivate(release_id: ID, payload: ActivationRequest, session: DatabaseSession, context: Admin):
    return serving.change_activation(session, context, release_id, payload, activate=False)


@router.get("/forecasts/eligibility")
def eligibility(session: DatabaseSession, context: Admin):
    return serving.eligibility(session, context)


@router.post("/forecasts/generate", status_code=201)
def generate(payload: ForecastRequest, session: DatabaseSession, context: Admin, response: Response):
    result, created = serving.generate(session, context, payload)
    response.status_code = 201 if created else 200
    return result


@router.get("/forecasts")
def forecasts(session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return serving.forecasts(session, context, page=page, page_size=page_size)


@router.get("/forecasts/{forecast_id}")
def forecast(forecast_id: ID, session: DatabaseSession, context: Admin):
    return serving.get_forecast(session, context, forecast_id)


@router.get("/forecasts/{forecast_id}/points")
def points(forecast_id: ID, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 50,
           product_id: Annotated[int | None, Query(gt=0)] = None):
    return serving.forecast_points(session, context, forecast_id, page=page, page_size=page_size, product_id=product_id)


@router.get("/reorder/assessments")
def assessments(session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return serving.assessments(session, context, page=page, page_size=page_size)


@router.post("/reorder/assessments", status_code=201)
def create_assessment(payload: ReorderRequest, session: DatabaseSession, context: Admin, response: Response):
    result, created = serving.create_assessment(session, context, payload)
    response.status_code = 201 if created else 200
    return result


@router.get("/reorder/assessments/{assessment_id}")
def assessment(assessment_id: ID, session: DatabaseSession, context: Admin):
    return serving.get_assessment(session, context, assessment_id)
