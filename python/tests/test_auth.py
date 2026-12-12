"""HTTP authentication, live membership authorization and real MySQL persistence."""

from datetime import UTC, datetime

import jwt
import pytest
from sqlalchemy import func, select

from app.core.security import ALGORITHM, TokenIdentity, verify_password
from app.models import Role, StoreMembership, User
from app.schemas.auth import CreateCashierRequest
from app.services.auth import PermissionDenied, create_cashier, current_context

pytestmark = pytest.mark.integration


def login(client, world, **overrides):
    return client.post(
        "/api/auth/login",
        json={
            "email": world.admin.email,
            "password": world.password,
            "store_code": world.store.code,
        }
        | overrides,
    )


def test_successful_login_profile_store_and_persistent_last_login(
    auth_client, auth_world
):
    response = login(
        auth_client,
        auth_world,
        email=auth_world.admin.email.upper(),
        store_code=auth_world.store.code.lower(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 1800
    assert body["expires_at"]
    assert body["role"] == "ADMIN"
    assert body["user"]["id"] == auth_world.admin.id
    assert body["store"]["id"] == auth_world.store.id
    assert "password" not in response.text
    assert auth_world.admin.last_login_at is not None
    assert response.headers["Cache-Control"] == "no-store"
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    me = auth_client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == {key: body[key] for key in ("user", "store", "role")}
    store = auth_client.get("/api/stores/current", headers=headers)
    assert store.status_code == 200
    assert store.json()["code"] == auth_world.store.code


@pytest.mark.parametrize(
    "failure",
    [
        "password",
        "unknown-user",
        "invalid-store",
        "unrelated-store",
        "disabled-user",
        "disabled-store",
        "disabled-membership",
    ],
)
def test_invalid_login_states_share_generic_response(auth_client, auth_world, failure):
    overrides = {}
    if failure == "password":
        overrides["password"] = "Incorrect-Password7!"
    elif failure == "unknown-user":
        overrides["email"] = f"unknown-{auth_world.suffix}@example.com"
    elif failure == "invalid-store":
        overrides["store_code"] = "STORE-DOES-NOT-EXIST"
    elif failure == "unrelated-store":
        overrides["store_code"] = auth_world.other_store.code
    elif failure == "disabled-user":
        auth_world.admin.is_active = False
    elif failure == "disabled-store":
        auth_world.store.is_active = False
    elif failure == "disabled-membership":
        auth_world.admin_membership.is_active = False
    auth_world.session.flush()
    response = login(auth_client, auth_world, **overrides)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication credentials."}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert auth_world.admin.last_login_at is None


@pytest.mark.parametrize(
    "path", ["/api/auth/me", "/api/stores/current", "/api/admin/users"]
)
def test_missing_authentication_header(auth_client, path):
    response = auth_client.get(path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication credentials."}


@pytest.mark.parametrize("kind", ["expired", "signature", "malformed"])
def test_bad_access_token_http(auth_client, auth_world, auth_settings, kind):
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "sub": str(auth_world.admin.id),
        "store_id": auth_world.store.id,
        "iat": now - 1800,
        "exp": now + 1800,
        "iss": auth_settings.jwt_issuer,
        "aud": auth_settings.jwt_audience,
    }
    secret = auth_settings.jwt_secret_key.get_secret_value()
    if kind == "expired":
        claims["exp"] = now - 1
    elif kind == "signature":
        secret = "separate-test-signature-secret-00000000000000"
    token = (
        jwt.encode(claims, secret, algorithm=ALGORITHM)
        if kind != "malformed"
        else "invalid.token.value"
    )
    response = auth_client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401


def test_admin_list_scoped_to_current_store(auth_client, auth_world, admin_headers):
    response = auth_client.get("/api/admin/users", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert {item["id"] for item in body["items"]} == {
        auth_world.admin.id,
        auth_world.cashier.id,
    }
    assert body["total"] == 2
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert auth_world.outsider.email not in response.text
    assert "password" not in response.text
    paged = auth_client.get("/api/admin/users?limit=1&offset=1", headers=admin_headers)
    assert paged.status_code == 200
    assert len(paged.json()["items"]) == 1
    assert paged.json()["total"] == 2
    assert (
        auth_client.get("/api/admin/users?limit=101", headers=admin_headers).status_code
        == 422
    )


def test_admin_creates_only_hashed_cashier_in_current_store(
    auth_client, auth_world, admin_headers
):
    email = f"new-{auth_world.suffix}@example.com"
    password = "New-Cashier7!Password"
    response = auth_client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={
            "full_name": "  New Cashier  ",
            "email": email.upper(),
            "password": password,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["full_name"] == "New Cashier"
    assert body["email"] == email
    assert body["role"] == "CASHIER"
    assert "password" not in response.text
    user = auth_world.session.scalar(select(User).where(User.id == body["id"]))
    assert user.password_hash != password
    assert verify_password(password, user.password_hash)
    membership = auth_world.session.scalar(
        select(StoreMembership).where(StoreMembership.user_id == user.id)
    )
    assert membership.store_id == auth_world.store.id
    assert membership.role == Role.CASHIER
    signed_in = login(auth_client, auth_world, email=email, password=password)
    assert signed_in.status_code == 200
    assert signed_in.json()["role"] == "CASHIER"


@pytest.mark.parametrize("existing", ["admin", "outsider"])
def test_duplicate_global_email_is_conflict_and_never_attaches_or_resets(
    auth_client, auth_world, admin_headers, existing
):
    user = getattr(auth_world, existing)
    old_hash = user.password_hash
    old_memberships = auth_world.session.scalar(
        select(func.count())
        .select_from(StoreMembership)
        .where(StoreMembership.user_id == user.id)
    )
    response = auth_client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={
            "full_name": "Attempted Replacement",
            "email": user.email.upper(),
            "password": "Attempted-New7!Password",
        },
    )
    assert response.status_code == 409
    assert response.json() == {
        "detail": "An account could not be created with these details."
    }
    assert user.password_hash == old_hash
    assert (
        auth_world.session.scalar(
            select(func.count()).select_from(User).where(User.email == user.email)
        )
        == 1
    )
    assert (
        auth_world.session.scalar(
            select(func.count())
            .select_from(StoreMembership)
            .where(StoreMembership.user_id == user.id)
        )
        == old_memberships
    )


def test_cashier_cannot_list_create_or_promote_users(
    auth_client, auth_world, cashier_headers
):
    assert (
        auth_client.get("/api/admin/users", headers=cashier_headers).status_code == 403
    )
    assert (
        auth_client.post(
            "/api/admin/users",
            headers=cashier_headers,
            json={
                "full_name": "Attempt",
                "email": f"attempt-{auth_world.suffix}@example.com",
                "password": "Attempted-Password7!",
            },
        ).status_code
        == 403
    )
    context = current_context(
        auth_world.session, TokenIdentity(auth_world.cashier.id, auth_world.store.id)
    )
    with pytest.raises(PermissionDenied):
        create_cashier(
            auth_world.session,
            context,
            CreateCashierRequest(
                full_name="Attempt",
                email=f"attempt-{auth_world.suffix}@example.com",
                password="Attempted-Password7!",
            ),
        )


@pytest.mark.parametrize("override", [{"role": "ADMIN"}, {"store_id": 999999}])
def test_admin_creation_rejects_arbitrary_role_or_store(
    auth_client, auth_world, admin_headers, override
):
    response = auth_client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={
            "full_name": "Attempt",
            "email": f"attempt-{auth_world.suffix}@example.com",
            "password": "Attempted-Password7!",
        }
        | override,
    )
    assert response.status_code == 422


@pytest.mark.parametrize("change", ["user", "store", "membership", "membership-delete"])
def test_existing_token_is_rejected_when_account_state_changes(
    auth_client, auth_world, admin_headers, change
):
    assert auth_client.get("/api/auth/me", headers=admin_headers).status_code == 200
    if change == "user":
        auth_world.admin.is_active = False
    elif change == "store":
        auth_world.store.is_active = False
    elif change == "membership":
        auth_world.admin_membership.is_active = False
    else:
        auth_world.session.delete(auth_world.admin_membership)
    auth_world.session.flush()
    response = auth_client.get("/api/auth/me", headers=admin_headers)
    assert response.status_code == 401


def test_role_authorization_rechecks_current_membership(
    auth_client, auth_world, admin_headers
):
    assert auth_client.get("/api/admin/users", headers=admin_headers).status_code == 200
    auth_world.admin_membership.role = Role.CASHIER
    auth_world.session.flush()
    assert auth_client.get("/api/admin/users", headers=admin_headers).status_code == 403
    assert (
        auth_client.get("/api/auth/me", headers=admin_headers).json()["role"]
        == "CASHIER"
    )


def test_signed_role_claim_cannot_elevate_cashier(
    auth_client, auth_world, auth_settings
):
    now = int(datetime.now(UTC).timestamp())
    token = jwt.encode(
        {
            "sub": str(auth_world.cashier.id),
            "store_id": auth_world.store.id,
            "iat": now,
            "exp": now + 60,
            "iss": auth_settings.jwt_issuer,
            "aud": auth_settings.jwt_audience,
            "role": "ADMIN",
        },
        auth_settings.jwt_secret_key.get_secret_value(),
        algorithm=ALGORITHM,
    )
    assert (
        auth_client.get(
            "/api/admin/users", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 403
    )


def test_signed_unrelated_store_context_is_denied(
    auth_client, auth_world, auth_settings
):
    now = int(datetime.now(UTC).timestamp())
    token = jwt.encode(
        {
            "sub": str(auth_world.admin.id),
            "store_id": auth_world.other_store.id,
            "iat": now,
            "exp": now + 60,
            "iss": auth_settings.jwt_issuer,
            "aud": auth_settings.jwt_audience,
        },
        auth_settings.jwt_secret_key.get_secret_value(),
        algorithm=ALGORITHM,
    )
    assert (
        auth_client.get(
            "/api/stores/current", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 401
    )


def test_weak_password_invalid_email_and_blank_name_are_rejected(
    auth_client, auth_world, admin_headers
):
    base = {
        "full_name": "New Account",
        "email": f"new-{auth_world.suffix}@example.com",
        "password": "New-Account7!Password",
    }
    for change in ({"password": "weak"}, {"email": "invalid"}, {"full_name": "  "}):
        response = auth_client.post(
            "/api/admin/users", headers=admin_headers, json=base | change
        )
        assert response.status_code == 422
        assert "New-Account7!Password" not in response.text
