"""Reusable authenticated identity, current store and role dependencies."""

from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_database_session
from app.core.security import InvalidAccessToken, decode_access_token
from app.models import Role, Store, User
from app.services.auth import AuthContext, current_context

DatabaseSession = Annotated[Session, Depends(get_database_session)]
bearer = HTTPBearer(auto_error=False, scheme_name="AccessToken")


def get_current_context(
    session: DatabaseSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthContext:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        identity = decode_access_token(credentials.credentials)
    except InvalidAccessToken:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    return current_context(session, identity)


CurrentContext = Annotated[AuthContext, Depends(get_current_context)]


def get_current_user(context: CurrentContext) -> User:
    return context.user


def get_current_store(context: CurrentContext) -> Store:
    return context.store


def require_role(*roles: Role):
    def check_role(context: CurrentContext) -> AuthContext:
        if context.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return context

    return check_role
