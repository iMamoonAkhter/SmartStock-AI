"""Exercise the running Vite/FastAPI stack with temporary random MySQL accounts.

Only records created by this invocation are removed. No credentials are printed.
Run from python/ with the existing virtual environment and development services.
"""

import json
import secrets
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, select

from app.core.config import get_settings
from app.core.database import close_database, get_session_factory
from app.models import Role, Store, StoreMembership, User
from app.services.bootstrap import InitialAdminInput, initialize_admin

BASE_URL = "http://127.0.0.1:5173"


def request(
    path, *, payload=None, token=None, expected=200, method=None,
    raw_body=None, content_type=None, decode_json=True, timeout=15,
):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None and raw_body is not None:
        raise ValueError("Supply one request body format.")
    data = raw_body
    if content_type is not None:
        headers["Content-Type"] = content_type
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        response = urlopen(req, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        content = response.read(100000)
        assert response.code == expected, "Unexpected live HTTP status (body hidden)"
        assert b"password_hash" not in content, "Sensitive field appeared in response"
        return json.loads(content) if decode_json else content


def main() -> int:
    settings = get_settings()
    if settings.app_env != "development":
        print("Refusing to create verification records outside APP_ENV=development.")
        return 1
    suffix = uuid4().hex
    code = f"VERIFY-{suffix.upper()}"
    admin_email = f"verify-admin-{suffix}@example.com"
    cashier_email = f"verify-cashier-{suffix}@example.com"
    password = "Aa7!" + secrets.token_urlsafe(32)
    cashier_password = "Bb8!" + secrets.token_urlsafe(32)
    store_id = None
    admin_id = None
    result_code = 1
    try:
        with get_session_factory()() as session, session.begin():
            result = initialize_admin(session, InitialAdminInput(
                store_code=code, store_name="Temporary integration verification",
                full_name="Temporary verification admin", email=admin_email,
                password=password,
            ))
            assert result.created_store and result.created_user and result.created_membership
            store_id, admin_id = result.store_id, result.user_id

        login = request("/api/auth/login", payload={
            "email": admin_email.upper(), "password": password, "store_code": code.lower(),
        })
        assert login["role"] == "ADMIN" and login["user"]["id"] == admin_id
        assert password not in json.dumps(login)
        token = login["access_token"]
        identity = request("/api/auth/me", token=token)
        assert identity["store"]["id"] == store_id and identity["role"] == "ADMIN"
        assert request("/api/stores/current", token=token)["code"] == code
        print("PASS live login, JWT identity and current store through Vite -> FastAPI -> MySQL.")

        created = request("/api/admin/users", token=token, expected=201, payload={
            "full_name": "Temporary verification cashier", "email": cashier_email,
            "password": cashier_password,
        })
        assert created["role"] == "CASHIER"
        listed = request("/api/admin/users", token=token)
        assert {item["email"] for item in listed["items"]} == {admin_email, cashier_email}
        request("/api/admin/users", token=token, expected=409, payload={
            "full_name": "Duplicate attempt", "email": cashier_email.upper(),
            "password": cashier_password,
        })
        print("PASS admin cashier creation, committed persistence, store-scoped listing and duplicate handling.")

        cashier = request("/api/auth/login", payload={
            "email": cashier_email, "password": cashier_password, "store_code": code,
        })
        cashier_token = cashier["access_token"]
        assert cashier["role"] == "CASHIER"
        assert request("/api/auth/me", token=cashier_token)["role"] == "CASHIER"
        request("/api/admin/users", token=cashier_token, expected=403)
        request("/api/auth/me", expected=401)
        request("/api/auth/login", expected=401, payload={
            "email": admin_email, "password": "Incorrect7!Password", "store_code": code,
        })
        print("PASS cashier authorization and consistent invalid/missing credential responses.")

        with get_session_factory()() as session, session.begin():
            membership = session.scalar(select(StoreMembership).where(
                StoreMembership.store_id == store_id, StoreMembership.user_id == admin_id,
            ))
            membership.role = Role.CASHIER
        request("/api/admin/users", token=token, expected=403)
        assert request("/api/auth/me", token=token)["role"] == "CASHIER"
        print("PASS current MySQL membership role overrides an already-issued token.")
        result_code = 0
    except Exception:  # noqa: BLE001 - never print credential-bearing client/DB exceptions
        print("FAIL live authentication verification; sensitive response details suppressed.", file=sys.stderr)
    finally:
        if store_id is not None:
            try:
                with get_session_factory()() as session, session.begin():
                    store = session.get(Store, store_id)
                    assert store is not None and store.code == code
                    # Exact generated identities and store ID: never bulk-delete
                    # existing application records or anything outside this run.
                    users = session.scalars(select(User).where(
                        User.email.in_([admin_email, cashier_email])
                    )).all()
                    ids = [user.id for user in users]
                    members = session.scalars(select(StoreMembership).where(
                        StoreMembership.store_id == store_id
                    )).all()
                    assert all(member.user_id in ids for member in members)
                    assert all(session.scalar(select(func.count()).select_from(StoreMembership).where(
                        StoreMembership.user_id == user_id, StoreMembership.store_id != store_id
                    )) == 0 for user_id in ids)
                    session.execute(delete(StoreMembership).where(
                        StoreMembership.store_id == store_id, StoreMembership.user_id.in_(ids)
                    ))
                    session.execute(delete(User).where(User.id.in_(ids)))
                    session.delete(store)
                print("Removed only this run's temporary store, memberships and users.")
            except Exception:  # noqa: BLE001 - leave records intact if cleanup safety checks fail
                print("Temporary-record cleanup could not complete safely; review VERIFY- records.", file=sys.stderr)
                result_code = 1
        close_database()
    return result_code


if __name__ == "__main__":
    sys.exit(main())
