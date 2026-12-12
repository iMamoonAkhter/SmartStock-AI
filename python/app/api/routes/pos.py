"""Private store-scoped cash POS routes; ADMIN owns financial returns."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import BeforeValidator

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.inventory import IdempotencyKey, _expiry
from app.schemas.pos import ReturnCreate, SaleCreate, SaleQuoteRequest
from app.services import pos
from app.services.auth import AuthContext


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/pos", tags=["Cash POS"], dependencies=[Depends(private_response)])
Reader = Annotated[AuthContext, Depends(require_role(Role.ADMIN, Role.CASHIER))]
Admin = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]
RecordID = Annotated[int, Path(gt=0)]
DateFilter = Annotated[date | None, BeforeValidator(_expiry)]


@router.get("/catalog/search")
def catalog_search(
    session: DatabaseSession, context: Reader,
    query: Annotated[str, Query(max_length=200)] = "", exact: bool = False,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return pos.catalog_search(session, context, query=query, exact=exact, page=page, page_size=page_size)


@router.post("/sales/quote")
def quote(payload: SaleQuoteRequest, session: DatabaseSession, context: Reader):
    return pos.quote(session, context, payload)


@router.post("/sales", status_code=201)
def create_sale(payload: SaleCreate, session: DatabaseSession, context: Reader, response: Response):
    result, replayed = pos.create_sale(session, context, payload)
    response.status_code = 200 if replayed else 201
    return result


@router.get("/sales")
def sales(
    session: DatabaseSession, context: Reader,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str, Query(max_length=200)] = "",
    date_from: DateFilter = None, date_to: DateFilter = None,
    sort_by: Literal["created_at", "business_date", "receipt_number", "total"] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return pos.list_sales(session, context, page=page, page_size=page_size, search=search,
                          date_from=date_from, date_to=date_to, sort_by=sort_by, sort_order=sort_order)


@router.get("/sales/recover")
def recover(
    session: DatabaseSession, context: Reader,
    idempotency_key: Annotated[IdempotencyKey, Query()],
):
    return pos.recover_sale(session, context, idempotency_key)


@router.get("/sales/{sale_id}")
def sale(sale_id: RecordID, session: DatabaseSession, context: Reader):
    return pos.get_sale(session, context, sale_id)


@router.get("/sales/{sale_id}/returns")
def returns(sale_id: RecordID, session: DatabaseSession, context: Reader):
    return pos.list_returns(session, context, sale_id)


@router.post("/sales/{sale_id}/returns", status_code=201)
def return_sale(sale_id: RecordID, payload: ReturnCreate, session: DatabaseSession, context: Admin, response: Response):
    result, replayed = pos.create_return(session, context, sale_id, payload)
    response.status_code = 200 if replayed else 201
    return result


@router.get("/summary")
def summary(session: DatabaseSession, context: Admin, date_from: DateFilter = None, date_to: DateFilter = None):
    return pos.summary(session, context, date_from=date_from, date_to=date_to)
