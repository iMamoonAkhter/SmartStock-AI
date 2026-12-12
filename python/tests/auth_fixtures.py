"""Real-MySQL auth fixtures; every inserted record is rolled back, never deleted."""

import secrets
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_database_engine, get_database_session
from app.core.security import hash_password, issue_access_token
from app.main import create_app
from app.models import Role, Store, StoreMembership, User

TEST_PASSWORD = "Verification-Only7!Phrase"


@pytest.fixture
def auth_settings(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", secrets.token_urlsafe(48))
    monkeypatch.setenv("JWT_ACCESS_TOKEN_MINUTES", "30")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture
def auth_database(auth_settings):
    if auth_settings.database_url is None:
        pytest.skip(
            "DATABASE_URL is not configured for real MySQL authentication tests"
        )
    engine = get_database_engine()
    try:
        connection = engine.connect()
    except OperationalError as error:
        if getattr(error.orig, "args", (None,))[0] == 2003:
            pytest.skip("MySQL is unreachable at the configured local endpoint")
        raise
    try:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
        assert {"users", "stores", "store_memberships"} <= set(
            inspect(connection).get_table_names()
        ), "MySQL is available but Phase 2 migrations have not been applied"
        connection.rollback()
        transaction = connection.begin()
        session = Session(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
    finally:
        connection.close()


@pytest.fixture
def auth_world(auth_database):
    session = auth_database
    suffix = uuid4().hex[:20]
    password_hash = hash_password(TEST_PASSWORD)
    store = Store(
        code=f"TEST-{suffix}-A", name="Auth integration store A", is_active=True
    )
    other_store = Store(
        code=f"TEST-{suffix}-B", name="Auth integration store B", is_active=True
    )
    admin = User(
        full_name="Test Admin",
        email=f"admin-{suffix}@example.com",
        password_hash=password_hash,
        is_active=True,
    )
    cashier = User(
        full_name="Test Cashier",
        email=f"cashier-{suffix}@example.com",
        password_hash=password_hash,
        is_active=True,
    )
    outsider = User(
        full_name="Other Store User",
        email=f"other-{suffix}@example.com",
        password_hash=password_hash,
        is_active=True,
    )
    session.add_all([store, other_store, admin, cashier, outsider])
    session.flush()
    admin_membership = StoreMembership(
        user_id=admin.id, store_id=store.id, role=Role.ADMIN, is_active=True
    )
    cashier_membership = StoreMembership(
        user_id=cashier.id, store_id=store.id, role=Role.CASHIER, is_active=True
    )
    other_membership = StoreMembership(
        user_id=outsider.id, store_id=other_store.id, role=Role.ADMIN, is_active=True
    )
    session.add_all([admin_membership, cashier_membership, other_membership])
    session.flush()
    return SimpleNamespace(
        session=session,
        store=store,
        other_store=other_store,
        admin=admin,
        cashier=cashier,
        outsider=outsider,
        admin_membership=admin_membership,
        cashier_membership=cashier_membership,
        other_membership=other_membership,
        suffix=suffix,
        password=TEST_PASSWORD,
    )


@pytest.fixture
def auth_client(auth_world):
    application = create_app()

    def override_database():
        yield auth_world.session

    application.dependency_overrides[get_database_session] = override_database
    with TestClient(application) as client:
        yield client
    application.dependency_overrides.clear()


@pytest.fixture
def admin_headers(auth_world):
    token = issue_access_token(auth_world.admin.id, auth_world.store.id)
    return {"Authorization": f"Bearer {token.token}"}


@pytest.fixture
def cashier_headers(auth_world):
    token = issue_access_token(auth_world.cashier.id, auth_world.store.id)
    return {"Authorization": f"Bearer {token.token}"}
