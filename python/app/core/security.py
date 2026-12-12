"""Password hashing and strictly validated, short-lived access tokens."""

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from app.core.config import get_settings

ALGORITHM = "HS256"
PASSWORD_POLICY = (
    "Password must contain 12 to 128 characters, including uppercase and lowercase "
    "letters, a number, and a symbol."
)
password_hasher = PasswordHash.recommended()


class AuthenticationConfigurationError(RuntimeError):
    """Access tokens cannot be issued or checked with this configuration."""


class InvalidAccessToken(ValueError):
    """The supplied access token is invalid; never include its value in errors."""


@dataclass(frozen=True)
class AccessToken:
    token: str
    expires_at: datetime
    expires_in: int


@dataclass(frozen=True)
class TokenIdentity:
    user_id: int
    store_id: int


def validate_password(password: str) -> str:
    if (
        not isinstance(password, str)
        or not 12 <= len(password) <= 128
        or not re.search(r"[A-Z]", password)
        or not re.search(r"[a-z]", password)
        or not re.search(r"[0-9]", password)
        or not re.search(r"[^A-Za-z0-9\s]", password)
        or any(ord(char) < 32 for char in password)
    ):
        raise ValueError(PASSWORD_POLICY)
    return password


def hash_password(password: str) -> str:
    """Only hash policy-compliant passwords for newly created accounts."""
    return password_hasher.hash(validate_password(password))


def verify_password(password: str, password_hash: str) -> bool:
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        return False
    try:
        return password_hasher.verify(password, password_hash)
    except (UnknownHashError, ValueError, TypeError):
        return False


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    # A process-local random value gives unknown accounts the same Argon2 work.
    return password_hasher.hash(secrets.token_urlsafe(32))


def verify_dummy_password(password: str) -> None:
    verify_password(password, _dummy_password_hash())


def get_signing_key() -> str:
    configured = get_settings().jwt_secret_key
    if configured is None or len(configured.get_secret_value().encode("utf-8")) < 32:
        raise AuthenticationConfigurationError("Authentication is not configured")
    return configured.get_secret_value()


def issue_access_token(user_id: int, store_id: int) -> AccessToken:
    settings = get_settings()
    now = datetime.now(UTC).replace(microsecond=0)
    lifetime = settings.jwt_access_token_minutes * 60
    expires_at = now + timedelta(seconds=lifetime)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "store_id": store_id,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
        },
        get_signing_key(),
        algorithm=ALGORITHM,
    )
    return AccessToken(token=token, expires_at=expires_at, expires_in=lifetime)


def decode_access_token(token: str) -> TokenIdentity:
    settings = get_settings()
    key = get_signing_key()
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "store_id", "iat", "exp", "iss", "aud"]},
        )
        subject = claims["sub"]
        store_id = claims["store_id"]
        if (
            not isinstance(subject, str)
            or not subject.isascii()
            or not subject.isdecimal()
            or subject.startswith("0")
            or len(subject) > 19
            or type(store_id) is not int
            or store_id <= 0
            or store_id > 2**63 - 1
            or type(claims["iat"]) is not int
            or type(claims["exp"]) is not int
            or claims["exp"] <= claims["iat"]
        ):
            raise InvalidAccessToken("Invalid authentication credentials")
        return TokenIdentity(user_id=int(subject), store_id=store_id)
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise InvalidAccessToken("Invalid authentication credentials") from None
