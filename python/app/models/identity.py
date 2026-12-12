"""Store, user and current-role membership records."""

from datetime import datetime
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy import (
    Enum as SqlEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.common import TABLE_OPTIONS, CreatedAtMixin, TimestampMixin


class Role(str, Enum):
    ADMIN = "ADMIN"
    CASHIER = "CASHIER"


class Store(TimestampMixin, Base):
    __tablename__ = "stores"
    __table_args__ = (UniqueConstraint("code", name="uq_stores_code"), TABLE_OPTIONS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(150))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(32))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Karachi", server_default="Asia/Karachi")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    memberships: Mapped[list["StoreMembership"]] = relationship(back_populates="store", passive_deletes="all")


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"), TABLE_OPTIONS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime())
    memberships: Mapped[list["StoreMembership"]] = relationship(back_populates="user", passive_deletes="all")


class StoreMembership(CreatedAtMixin, Base):
    __tablename__ = "store_memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "store_id", name="uq_memberships_user_store"),
        Index("ix_memberships_store_role", "store_id", "role"),
        TABLE_OPTIONS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", name="fk_memberships_user", ondelete="RESTRICT"))
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id", name="fk_memberships_store", ondelete="RESTRICT"))
    role: Mapped[Role] = mapped_column(SqlEnum(Role, name="membership_role", native_enum=True, validate_strings=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    user: Mapped[User] = relationship(back_populates="memberships")
    store: Mapped[Store] = relationship(back_populates="memberships")
