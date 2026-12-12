"""Explicit request and response contracts; password hashes are never serialized."""

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    TypeAdapter,
    field_serializer,
    field_validator,
)

from app.core.security import validate_password
from app.models import Role


def normalize_email(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")  # noqa: TRY004 - Pydantic validators require ValueError
    normalized = str(TypeAdapter(EmailStr).validate_python(value.strip())).lower()
    if len(normalized) > 254:
        raise ValueError("Email address must contain at most 254 characters.")
    return normalized


def normalize_store_code(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid store code.")  # noqa: TRY004 - Pydantic validators require ValueError
    normalized = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,63}", normalized):
        raise ValueError(
            "Store code must contain 1 to 64 letters, numbers, hyphens or underscores."
        )
    return normalized


def validate_full_name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a full name.")  # noqa: TRY004 - Pydantic validators require ValueError
    normalized = value.strip()
    if not 1 <= len(normalized) <= 150 or any(ord(char) < 32 for char in normalized):
        raise ValueError("Full name must contain 1 to 150 printable characters.")
    return normalized


class SafeModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class LoginRequest(StrictRequest):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)
    store_code: str = Field(min_length=1, max_length=64)

    _email = field_validator("email", mode="before")(normalize_email)
    _store_code = field_validator("store_code", mode="before")(normalize_store_code)


class CreateCashierRequest(StrictRequest):
    full_name: str
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=128)

    _name = field_validator("full_name", mode="before")(validate_full_name)
    _email = field_validator("email", mode="before")(normalize_email)

    @field_validator("password")
    @classmethod
    def strong_password(cls, value: SecretStr) -> SecretStr:
        validate_password(value.get_secret_value())
        return value


class UserResponse(SafeModel):
    id: int
    full_name: str
    email: EmailStr
    is_active: bool


class StoreResponse(SafeModel):
    id: int
    code: str
    name: str
    address: str | None
    phone: str | None
    timezone: str
    is_active: bool


class SessionResponse(SafeModel):
    user: UserResponse
    store: StoreResponse
    role: Role


class LoginResponse(SessionResponse):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    expires_at: datetime


class AdminUserResponse(UserResponse):
    role: Role
    membership_is_active: bool
    created_at: datetime
    last_login_at: datetime | None

    @field_serializer("created_at", "last_login_at")
    def utc_timestamp(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        # MySQL stores naive UTC; make its meaning explicit over HTTP.
        return value.replace(tzinfo=UTC).isoformat()


class AdminUserList(SafeModel):
    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int
