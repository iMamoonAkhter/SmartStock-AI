"""Shared storage conventions. Datetimes are naive values representing UTC."""

from datetime import UTC, datetime

from sqlalchemy import DateTime, text
from sqlalchemy.orm import Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


TABLE_OPTIONS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(), default=utc_now, server_default=text("(UTC_TIMESTAMP())")
    )


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(), default=utc_now, onupdate=utc_now,
        server_default=text("(UTC_TIMESTAMP())"),
    )
