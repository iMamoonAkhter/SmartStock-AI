"""Connectivity checks only skip absent services; auth/configuration bugs fail."""

import pytest
from redis.exceptions import AuthenticationError, ConnectionError, TimeoutError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.core.database import get_database_engine
from app.core.redis_client import get_redis_client

pytestmark = pytest.mark.integration


def test_real_mysql_select_one():
    if get_settings().database_url is None:
        pytest.skip("DATABASE_URL is not configured; start MySQL and configure python/.env")
    try:
        with get_database_engine().connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar_one() == 1
    except OperationalError as error:
        # PyMySQL 2003 means the server is unreachable; credentials/schema errors
        # such as 1045/1049 remain test failures rather than being hidden as skips.
        if getattr(error.orig, "args", (None,))[0] == 2003:
            pytest.skip("MySQL is unreachable at the configured local endpoint")
        raise


def test_real_redis_ping():
    try:
        assert get_redis_client().ping() is True
    except AuthenticationError:
        raise
    except (ConnectionError, TimeoutError):
        pytest.skip("Redis is unreachable at the configured local endpoint")
