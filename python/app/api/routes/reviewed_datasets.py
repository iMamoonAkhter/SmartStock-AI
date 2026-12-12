"""Separate ADMIN reviewed-dataset scope, assessment and approval API."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BeforeValidator

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.inventory import _expiry
from app.schemas.reviewed_datasets import DatasetApproval, DatasetAssessment
from app.services import reviewed_datasets as service
from app.services.auth import AuthContext


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/ml/reviewed-datasets", tags=["Reviewed ML datasets"], dependencies=[Depends(private_response)])
Admin = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
RecordID = Annotated[int, Path(gt=0)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]
OptionalDate = Annotated[date | None, BeforeValidator(_expiry)]


@router.get("")
def datasets(session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20,
             status: Literal["INELIGIBLE", "AWAITING_APPROVAL", "APPROVED"] | None = None):
    return service.list_datasets(session, context, page=page, page_size=page_size, status=status)


@router.post("/assess", status_code=201)
def assess(payload: DatasetAssessment, session: DatabaseSession, context: Admin, response: Response):
    value, replayed = service.assess(session, context, payload)
    response.status_code = 200 if replayed else 201
    return value


@router.get("/{dataset_id}")
def dataset(dataset_id: RecordID, session: DatabaseSession, context: Admin):
    return service.get_dataset(session, context, dataset_id)


@router.post("/{dataset_id}/approve", status_code=201)
def approve(dataset_id: RecordID, payload: DatasetApproval, session: DatabaseSession, context: Admin, response: Response):
    value, replayed = service.approve(session, context, dataset_id, payload)
    response.status_code = 200 if replayed else 201
    return value


@router.get("/{dataset_id}/lineage")
def lineage(dataset_id: RecordID, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 50,
            product_id: Annotated[int | None, Query(gt=0)] = None,
            date_from: OptionalDate = None, date_to: OptionalDate = None, state: Literal["ALL", "BLOCKED"] = "ALL"):
    return service.lineage(session, context, dataset_id, page=page, page_size=page_size,
        product_id=product_id, date_from=date_from, date_to=date_to, state=state)


@router.get("/{dataset_id}/events")
def events(dataset_id: RecordID, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return service.events(session, context, dataset_id, page=page, page_size=page_size)
