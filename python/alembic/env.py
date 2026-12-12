"""Migrate the FastAPI-owned MySQL schema with the application's settings."""

from alembic import context
from app import models  # noqa: F401 - import all mappings into Base.metadata
from app.core.database import Base, get_database_engine

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_database_engine().url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with get_database_engine().connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
