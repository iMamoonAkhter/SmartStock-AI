"""Explicit local-operator store/admin initialization; never runs at startup."""

from dataclasses import dataclass

from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models import Role, Store, StoreMembership, User
from app.schemas.auth import CreateCashierRequest, normalize_store_code


class InitialAdminInput(CreateCashierRequest):
    store_code: str = Field(min_length=1, max_length=64)
    store_name: str = Field(min_length=1, max_length=150)

    _code = field_validator("store_code", mode="before")(normalize_store_code)

    @field_validator("store_name")
    @classmethod
    def valid_store_name(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 150 or any(ord(char) < 32 for char in value):
            raise ValueError("Store name must contain 1 to 150 printable characters.")
        return value


class BootstrapConflict(ValueError):
    """Existing records require deliberate operator review, not a silent reset."""


@dataclass(frozen=True)
class BootstrapResult:
    store_id: int
    user_id: int
    membership_id: int
    created_store: bool
    created_user: bool
    created_membership: bool


def initialize_admin(session: Session, data: InitialAdminInput) -> BootstrapResult:
    """Caller owns transaction/commit; repeat runs preserve passwords and roles.

    An existing global account can join another store only after the operator
    proves its password. An existing cashier membership is never promoted.
    """
    store = session.scalar(select(Store).where(Store.code == data.store_code))
    created_store = store is None
    if store is None:
        store = Store(code=data.store_code, name=data.store_name)
        session.add(store)
        session.flush()
    elif not store.is_active:
        raise BootstrapConflict("An existing store is disabled; review it explicitly.")

    user = session.scalar(select(User).where(User.email == str(data.email)))
    created_user = user is None
    if user is None:
        user = User(
            full_name=data.full_name,
            email=str(data.email),
            password_hash=hash_password(data.password.get_secret_value()),
        )
        session.add(user)
        session.flush()
    elif not user.is_active or not verify_password(
        data.password.get_secret_value(), user.password_hash
    ):
        raise BootstrapConflict(
            "Existing account cannot be initialized with these details; no password was reset."
        )

    membership = session.scalar(select(StoreMembership).where(
        StoreMembership.user_id == user.id, StoreMembership.store_id == store.id
    ))
    created_membership = membership is None
    if membership is None:
        membership = StoreMembership(user_id=user.id, store_id=store.id, role=Role.ADMIN)
        session.add(membership)
        session.flush()
    elif membership.role != Role.ADMIN or not membership.is_active:
        raise BootstrapConflict(
            "Existing membership cannot be promoted or reactivated by initialization."
        )

    return BootstrapResult(
        store_id=store.id, user_id=user.id, membership_id=membership.id,
        created_store=created_store, created_user=created_user,
        created_membership=created_membership,
    )
