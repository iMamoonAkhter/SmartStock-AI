"""Security primitives and safe HTTP failures run independently of MySQL."""

import secrets
from datetime import UTC, datetime

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_database_session
from app.core.security import (
    ALGORITHM,
    AuthenticationConfigurationError,
    InvalidAccessToken,
    decode_access_token,
    hash_password,
    issue_access_token,
    validate_password,
    verify_password,
)
from app.main import create_app
from app.schemas.auth import CreateCashierRequest, LoginRequest


def test_argon2_hash_and_verification():
    password = "Long-Unique7!Password"
    encoded = hash_password(password)
    assert encoded.startswith("$argon2id$")
    assert encoded != password
    assert verify_password(password, encoded)
    assert not verify_password("Incorrect-Password8!", encoded)
    assert not verify_password(password, "not-a-valid-password-hash")


@pytest.mark.parametrize(
    "password",
    [
        "short7!A",
        "alllowercase7!here",
        "ALLUPPERCASE7!HERE",
        "NoDigitsHere!",
        "NoSymbolsHere77",
        "A" * 129,
        "ValidPassword7!\n",
    ],
)
def test_new_account_password_policy(password):
    with pytest.raises(ValueError):
        validate_password(password)


def test_request_normalization_and_password_secrecy():
    request = LoginRequest(
        email="  ADMIN@EXAMPLE.COM  ",
        password="private-value",
        store_code=" store-001 ",
    )
    assert request.email == "admin@example.com"
    assert request.store_code == "STORE-001"
    assert "private-value" not in repr(request)
    cashier = CreateCashierRequest(
        full_name="  New Cashier  ",
        email=" New@Example.com ",
        password="ValidPassword7!Long",
    )
    assert cashier.full_name == "New Cashier"
    assert cashier.email == "new@example.com"


def test_cashier_request_rejects_role_and_store_override():
    with pytest.raises(ValidationError):
        CreateCashierRequest(
            full_name="Person",
            email="person@example.com",
            password="ValidPassword7!Long",
            role="ADMIN",
            store_id=123,
        )


def test_jwt_round_trip_and_required_claims(auth_settings):
    token = issue_access_token(7, 11)
    identity = decode_access_token(token.token)
    assert identity.user_id == 7
    assert identity.store_id == 11
    assert token.expires_in == 1800
    assert token.expires_at.tzinfo is not None


def claims(settings):
    now = int(datetime.now(UTC).timestamp())
    return {
        "sub": "7",
        "store_id": 11,
        "iat": now,
        "exp": now + 1800,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"exp": 1},
        {"iss": "another-service"},
        {"aud": "another-client"},
        {"sub": 7},
        {"sub": "0"},
        {"sub": "-7"},
        {"sub": "07"},
        {"store_id": "11"},
        {"store_id": True},
        {"store_id": 0},
        {"iat": "123"},
        {"exp": "9999999999"},
        {"iat": 9999999999},
    ],
)
def test_jwt_rejects_expired_wrong_scope_and_malformed_claims(auth_settings, change):
    payload = claims(auth_settings) | change
    token = jwt.encode(
        payload, auth_settings.jwt_secret_key.get_secret_value(), algorithm=ALGORITHM
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token)


@pytest.mark.parametrize("missing", ["sub", "store_id", "iat", "exp", "iss", "aud"])
def test_jwt_requires_every_identity_claim(auth_settings, missing):
    payload = claims(auth_settings)
    del payload[missing]
    token = jwt.encode(
        payload, auth_settings.jwt_secret_key.get_secret_value(), algorithm=ALGORITHM
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token)


def test_jwt_rejects_wrong_signature_and_algorithm(auth_settings):
    token = jwt.encode(
        claims(auth_settings), secrets.token_urlsafe(48), algorithm=ALGORITHM
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token)
    token = jwt.encode(
        claims(auth_settings),
        auth_settings.jwt_secret_key.get_secret_value(),
        algorithm="HS384",
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token)


def test_missing_jwt_configuration_preserves_health_and_disables_auth(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "")
    get_settings.cache_clear()
    try:
        with TestClient(create_app()) as client:
            assert client.get("/api/health").status_code == 200
            response = client.post(
                "/api/auth/login",
                json={
                    "email": "user@example.com",
                    "password": "private-password",
                    "store_code": "STORE-001",
                },
            )
            assert response.status_code == 503
            assert "private-password" not in response.text
        with pytest.raises(AuthenticationConfigurationError):
            issue_access_token(7, 11)
    finally:
        get_settings.cache_clear()


def test_validation_response_does_not_echo_passwords_or_body(auth_settings):
    secret = "sensitive-value"
    with TestClient(create_app()) as client:
        response = client.post(
            "/api/auth/login",
            json={
                "email": "invalid",
                "password": secret,
                "store_code": "STORE-001",
                "unexpected": secret,
            },
        )
        assert response.status_code == 422
        assert secret not in response.text
        assert all(
            "input" not in error and "ctx" not in error
            for error in response.json()["detail"]
        )


def test_database_error_is_safe_service_unavailable(auth_settings):
    application = create_app()

    def unavailable():
        raise OperationalError("SELECT 1", {}, Exception("private-database-password"))
        yield  # pragma: no cover

    application.dependency_overrides[get_database_session] = unavailable
    with TestClient(application) as client:
        response = client.post(
            "/api/auth/login",
            json={
                "email": "user@example.com",
                "password": "private-input-password",
                "store_code": "STORE-001",
            },
        )
        assert response.status_code == 503
        assert response.json()["request_id"] == response.headers["X-Request-ID"]
        assert "private" not in response.text


def test_cors_allows_auth_post_and_authorization(auth_settings):
    with TestClient(create_app()) as client:
        response = client.options(
            "/api/auth/login",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert response.status_code == 200
        assert (
            response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
        )
