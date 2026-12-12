"""Store-aware authentication and administrative account operations."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import (
    AccessToken,
    TokenIdentity,
    get_signing_key,
    hash_password,
    issue_access_token,
    verify_dummy_password,
    verify_password,
)
from app.models import Role, Store, StoreMembership, User
from app.schemas.auth import AdminUserResponse, CreateCashierRequest, LoginRequest


class InvalidCredentials(ValueError):
    """All invalid credentials and disabled-account states share one response."""


class PermissionDenied(ValueError):
    """The current membership lacks the required permission."""


class AccountConflict(ValueError):
    """An account cannot safely be created with these details."""


@dataclass(frozen=True)
class AuthContext:
    user: User
    store: Store
    membership: StoreMembership

    @property
    def role(self) -> Role:
        return self.membership.role


def _active_context(session: Session, user_id: int, store_id: int) -> AuthContext:
    row = session.execute(
        select(User, Store, StoreMembership)
        .join(StoreMembership, StoreMembership.user_id == User.id)
        .join(Store, Store.id == StoreMembership.store_id)
        .where(User.id == user_id, Store.id == store_id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise InvalidCredentials("Invalid authentication credentials.")
    user, store, membership = row
    if not user.is_active or not store.is_active or not membership.is_active:
        raise InvalidCredentials("Invalid authentication credentials.")
    return AuthContext(user=user, store=store, membership=membership)


def authenticate(
    session: Session, payload: LoginRequest
) -> tuple[AuthContext, AccessToken]:
    # Missing signing configuration is detected before any credential lookup.
    get_signing_key()
    user = session.scalar(select(User).where(User.email == str(payload.email)))
    password = payload.password.get_secret_value()
    if user is None:
        verify_dummy_password(password)
        raise InvalidCredentials("Invalid authentication credentials.")
    password_is_valid = verify_password(password, user.password_hash)
    store = session.scalar(select(Store).where(Store.code == payload.store_code))
    if not password_is_valid or store is None:
        raise InvalidCredentials("Invalid authentication credentials.")
    context = _active_context(session, user.id, store.id)
    token = issue_access_token(user.id, store.id)
    user.last_login_at = datetime.now(UTC).replace(tzinfo=None)
    session.commit()
    return context, token


def current_context(session: Session, identity: TokenIdentity) -> AuthContext:
    return _active_context(session, identity.user_id, identity.store_id)


def assert_role(session: Session, context: AuthContext, *roles: Role) -> AuthContext:
    """Also protect service callers, independent of the HTTP route dependency."""
    refreshed = _active_context(session, context.user.id, context.store.id)
    if refreshed.role not in roles:
        raise PermissionDenied("You do not have permission to perform this action.")
    return refreshed


def safe_admin_user(user: User, membership: StoreMembership) -> AdminUserResponse:
    return AdminUserResponse(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        is_active=user.is_active,
        role=membership.role,
        membership_is_active=membership.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


def list_store_users(
    session: Session, context: AuthContext, *, limit: int, offset: int
) -> tuple[list[AdminUserResponse], int]:
    admin = assert_role(session, context, Role.ADMIN)
    conditions = StoreMembership.store_id == admin.store.id
    total = session.scalar(
        select(func.count()).select_from(StoreMembership).where(conditions)
    )
    rows = session.execute(
        select(User, StoreMembership)
        .join(StoreMembership, StoreMembership.user_id == User.id)
        .where(conditions)
        .order_by(User.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return [safe_admin_user(user, membership) for user, membership in rows], int(
        total or 0
    )


def create_cashier(
    session: Session, context: AuthContext, payload: CreateCashierRequest
) -> AdminUserResponse:
    admin = assert_role(session, context, Role.ADMIN)
    if (
        session.scalar(select(User.id).where(User.email == str(payload.email)))
        is not None
    ):
        # Do not attach an existing user, change a password, or reveal membership.
        raise AccountConflict("An account could not be created with these details.")
    user = User(
        full_name=payload.full_name,
        email=str(payload.email),
        password_hash=hash_password(payload.password.get_secret_value()),
        is_active=True,
    )
    try:
        session.add(user)
        session.flush()
        membership = StoreMembership(
            user_id=user.id, store_id=admin.store.id, role=Role.CASHIER, is_active=True
        )
        session.add(membership)
        session.flush()
        result = safe_admin_user(user, membership)
        session.commit()
        return result
    except IntegrityError:
        # A racing request may insert the same normalized email. Roll back the
        # complete account/membership transaction and use the same safe conflict.
        session.rollback()
        raise AccountConflict(
            "An account could not be created with these details."
        ) from None
