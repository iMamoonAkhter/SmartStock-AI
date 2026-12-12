"""Real MySQL bootstrap transactions; all generated test records are rolled back."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.database import get_database_engine
from app.core.security import verify_password
from app.models import Role, StoreMembership, User
from app.services.bootstrap import (
    BootstrapConflict,
    InitialAdminInput,
    initialize_admin,
)


@pytest.fixture
def bootstrap_session():
    try:
        connection = get_database_engine().connect()
    except OperationalError as error:
        if getattr(error.orig, "args", (None,))[0] == 2003:
            pytest.skip("MySQL unreachable; bootstrap tests require the migrated database")
        raise
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def new_input(**changes):
    suffix = uuid4().hex
    values = {
        "store_code": f"TEST-{suffix}", "store_name": "Bootstrap test store",
        "full_name": "Bootstrap Test", "email": f"bootstrap-{suffix}@example.com",
        "password": f"Test!7aA{suffix}",
    }
    values.update(changes)
    return InitialAdminInput(**values)


@pytest.mark.integration
def test_initialization_creates_hashed_admin_and_is_idempotent(bootstrap_session):
    data = new_input()
    first = initialize_admin(bootstrap_session, data)
    user = bootstrap_session.get(User, first.user_id)
    original_hash = user.password_hash
    assert original_hash.startswith("$argon2id$")
    assert verify_password(data.password.get_secret_value(), original_hash)
    second = initialize_admin(bootstrap_session, data)
    assert (first.store_id, first.user_id, first.membership_id) == (
        second.store_id, second.user_id, second.membership_id
    )
    assert not any((second.created_store, second.created_user, second.created_membership))
    assert user.password_hash == original_hash
    assert bootstrap_session.get(StoreMembership, first.membership_id).role == Role.ADMIN


@pytest.mark.integration
def test_existing_account_requires_password_proof_and_does_not_duplicate(bootstrap_session):
    data = new_input()
    first = initialize_admin(bootstrap_session, data)
    other = new_input(email=str(data.email), password=data.password)
    second = initialize_admin(bootstrap_session, other)
    assert first.user_id == second.user_id and first.store_id != second.store_id
    assert bootstrap_session.scalar(select(func.count()).select_from(User).where(User.email == str(data.email))) == 1
    wrong = new_input(store_code=data.store_code, email=str(data.email))
    with pytest.raises(BootstrapConflict):
        initialize_admin(bootstrap_session, wrong)
    assert verify_password(data.password.get_secret_value(), bootstrap_session.get(User, first.user_id).password_hash)


@pytest.mark.integration
@pytest.mark.parametrize("disabled", ["user", "membership", "store", "cashier"])
def test_initialization_does_not_reactivate_or_promote(bootstrap_session, disabled):
    data = new_input()
    result = initialize_admin(bootstrap_session, data)
    membership = bootstrap_session.get(StoreMembership, result.membership_id)
    if disabled == "cashier":
        membership.role = Role.CASHIER
    elif disabled == "membership":
        membership.is_active = False
    elif disabled == "user":
        bootstrap_session.get(User, result.user_id).is_active = False
    else:
        from app.models import Store
        bootstrap_session.get(Store, result.store_id).is_active = False
    bootstrap_session.flush()
    with pytest.raises(BootstrapConflict):
        initialize_admin(bootstrap_session, data)


def test_bootstrap_validation_never_exposes_secret():
    secret = "short-secret"
    with pytest.raises(ValidationError) as captured:
        new_input(password=secret)
    assert secret not in str(captured.value)


@pytest.mark.integration
def test_interactive_utility_uses_hidden_input_and_commits_one_transaction(monkeypatch, bootstrap_session, capsys):
    path = Path(__file__).resolve().parents[1] / "scripts/create_initial_admin.py"
    spec = importlib.util.spec_from_file_location("initial_admin_cli", path)
    utility = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(utility)
    data = new_input()
    answers = iter([data.store_code, data.store_name, data.full_name, str(data.email)])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    password = data.password.get_secret_value()
    monkeypatch.setattr(utility, "getpass", lambda _: password)
    # The CLI really commits its savepoint; the enclosing test transaction remains.
    monkeypatch.setattr(utility, "get_session_factory", lambda: lambda: Session(
        bind=bootstrap_session.get_bind(), join_transaction_mode="create_savepoint"
    ))
    monkeypatch.setattr(utility, "close_database", lambda: None)
    assert utility.main() == 0
    captured = capsys.readouterr()
    assert password not in captured.out + captured.err
    assert bootstrap_session.scalar(select(User).where(User.email == str(data.email))) is not None
