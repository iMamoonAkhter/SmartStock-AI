"""Lazy SQLAlchemy infrastructure. Importing this module never opens MySQL."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class DatabaseConfigurationError(RuntimeError):
    """The database cannot be configured from the current environment."""


class Base(DeclarativeBase):
    """Shared metadata for future models; no business tables exist in Phase 1."""


@lru_cache(maxsize=1)
def get_database_engine() -> Engine:
    configured_url = get_settings().database_url
    if configured_url is None:
        raise DatabaseConfigurationError("Database connection is not configured")
    try:
        url = make_url(configured_url.get_secret_value())
    except (ArgumentError, ValueError):
        raise DatabaseConfigurationError("Database configuration is invalid") from None
    if url.drivername != "mysql+pymysql":
        raise DatabaseConfigurationError("Database must use mysql+pymysql")
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=5,
        pool_timeout=5,
        connect_args={
            "connect_timeout": 3,
            "read_timeout": 3,
            "write_timeout": 3,
            "charset": "utf8mb4",
        },
        echo=False,
        hide_parameters=True,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_database_engine(), expire_on_commit=False)


def get_database_session() -> Iterator[Session]:
    """Use with Depends; callers explicitly commit successful write operations."""
    with get_session_factory()() as session:
        try:
            yield session
        except Exception:
            session.rollback()
            raise


def close_database() -> None:
    if get_database_engine.cache_info().currsize:
        get_database_engine().dispose()
    get_session_factory.cache_clear()
    get_database_engine.cache_clear()
