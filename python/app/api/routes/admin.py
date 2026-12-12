"""Administrative account endpoints; only CASHIER creation is exposed."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.dependencies import DatabaseSession, require_role
from app.models import Role
from app.schemas.auth import AdminUserList, AdminUserResponse, CreateCashierRequest
from app.services.auth import AuthContext, create_cashier, list_store_users

router = APIRouter(prefix="/admin", tags=["Administration"])
AdminContext = Annotated[AuthContext, Depends(require_role(Role.ADMIN))]


@router.get("/users", response_model=AdminUserList)
def users(
    session: DatabaseSession,
    context: AdminContext,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    items, total = list_store_users(session, context, limit=limit, offset=offset)
    response.headers["Cache-Control"] = "no-store"
    return AdminUserList(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/users", response_model=AdminUserResponse, status_code=status.HTTP_201_CREATED
)
def add_cashier(
    payload: CreateCashierRequest,
    session: DatabaseSession,
    context: AdminContext,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    return create_cashier(session, context, payload)
