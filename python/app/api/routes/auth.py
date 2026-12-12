"""JWT login and current profile endpoints."""

from fastapi import APIRouter, Response

from app.api.dependencies import CurrentContext, DatabaseSession
from app.schemas.auth import LoginRequest, LoginResponse, SessionResponse
from app.services.auth import authenticate

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, session: DatabaseSession, response: Response):
    context, token = authenticate(session, payload)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return LoginResponse(
        access_token=token.token,
        expires_in=token.expires_in,
        expires_at=token.expires_at,
        user=context.user,
        store=context.store,
        role=context.role,
    )


@router.get("/me", response_model=SessionResponse)
def me(context: CurrentContext, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return SessionResponse(user=context.user, store=context.store, role=context.role)
