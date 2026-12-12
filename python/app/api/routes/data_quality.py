"""Private ADMIN quality review API; facts are never mutated by these routes."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BeforeValidator

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.data_quality import (
    DayReopen,
    DayReview,
    OverlapResolve,
    PreviewCreate,
    ScanCreate,
    SourceCreate,
    SourceUpdate,
)
from app.schemas.inventory import _expiry
from app.services import data_quality as service
from app.services.auth import AuthContext


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/data-quality", tags=["Sales data quality"], dependencies=[Depends(private_response)])
Admin = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
DateQuery = Annotated[date, BeforeValidator(_expiry)]
OptionalDate = Annotated[date | None, BeforeValidator(_expiry)]
RecordID = Annotated[int, Path(gt=0)]
CaseID = Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def _created(response, result):
    value, replayed = result
    response.status_code = 200 if replayed else 201
    return value


@router.get("/sources")
def sources(session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 100):
    return service.list_sources(session, context, page=page, page_size=page_size)


@router.post("/sources", status_code=201)
def create_source(payload: SourceCreate, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.create_source(session, context, payload))


@router.patch("/sources/{source_id}")
def update_source(source_id: RecordID, payload: SourceUpdate, session: DatabaseSession, context: Admin):
    result, _ = service.update_source(session, context, source_id, payload)
    return result


@router.get("/sources/{source_id}/events")
def source_events(source_id: RecordID, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return service.source_events(session, context, source_id, page=page, page_size=page_size)


@router.get("/days")
def days(session: DatabaseSession, context: Admin, date_from: DateQuery, date_to: DateQuery, page: Page = 1, page_size: PageSize = 20):
    return service.list_days(session, context, date_from=date_from, date_to=date_to, page=page, page_size=page_size)


@router.get("/days/{local_date}")
def day(local_date: DateQuery, session: DatabaseSession, context: Admin):
    return service.get_day(session, context, local_date)


@router.post("/days/{local_date}/review", status_code=201)
def review_day(local_date: DateQuery, payload: DayReview, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.review_day(session, context, local_date, payload))


@router.post("/days/{local_date}/reopen", status_code=201)
def reopen_day(local_date: DateQuery, payload: DayReopen, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.reopen_day(session, context, local_date, payload))


@router.get("/days/{local_date}/events")
def day_events(local_date: DateQuery, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return service.day_events(session, context, local_date, page=page, page_size=page_size)


@router.get("/overlaps")
def overlaps(session: DatabaseSession, context: Admin, date_from: DateQuery, date_to: DateQuery, page: Page = 1, page_size: PageSize = 20, status: Literal["OPEN", "RESOLVED"] | None = None):
    return service.list_overlaps(session, context, date_from=date_from, date_to=date_to, page=page, page_size=page_size, status=status)


@router.post("/overlaps/scan", status_code=201)
def scan(payload: ScanCreate, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.scan_overlaps(session, context, payload))


@router.get("/overlaps/{case_id}")
def overlap(case_id: CaseID, session: DatabaseSession, context: Admin):
    return service.get_overlap(session, context, case_id)


@router.post("/overlaps/{case_id}/resolve", status_code=201)
def resolve(case_id: CaseID, payload: OverlapResolve, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.resolve_overlap(session, context, case_id, payload))


@router.get("/overlaps/{case_id}/events")
def overlap_events(case_id: CaseID, session: DatabaseSession, context: Admin, page: Page = 1, page_size: PageSize = 20):
    return service.overlap_events(session, context, case_id, page=page, page_size=page_size)


@router.get("/reconciliation")
def reconciliation(session: DatabaseSession, context: Admin, date_from: DateQuery, date_to: DateQuery):
    return service.reconciliation(session, context, date_from=date_from, date_to=date_to)


@router.post("/training-preview", status_code=201)
def preview(payload: PreviewCreate, session: DatabaseSession, context: Admin, response: Response):
    return _created(response, service.create_preview(session, context, payload))


@router.get("/training-preview/{preview_id}")
def preview_snapshot(preview_id: RecordID, session: DatabaseSession, context: Admin):
    return service.get_preview(session, context, preview_id)


@router.get("/summary")
def summary(session: DatabaseSession, context: Admin, date_from: OptionalDate = None, date_to: OptionalDate = None):
    return service.summary(session, context, date_from=date_from, date_to=date_to)
