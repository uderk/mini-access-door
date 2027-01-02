"""The saved users, in PostgreSQL.

The database is the source of truth for the door's PINs: the door keeps them only in RAM (they are
gone after a restart), so DoorSync writes them back from here.

A PIN is stored as it is, not hashed: the backend must be able to write it into the door again.
The API never returns it. The table is created at startup (create_all); schema migrations come when
the table first has to change.
"""

from __future__ import annotations

import enum

from sqlalchemy import CheckConstraint, Engine, Enum, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from door_master import registers

NAME_MAX_LENGTH = 40


class Base(DeclarativeBase):
    pass


class Role(enum.StrEnum):
    ADMIN = "admin"  # will manage users in the web app (login comes in a later PR)
    STANDARD = "standard"  # opens the door with a PIN


class User(Base):
    """A person. A user with a PIN holds one of the door's PIN slots; one without a PIN holds none."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), unique=True)
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="user_role", values_callable=lambda roles: [r.value for r in roles])
    )
    pin: Mapped[int | None] = mapped_column(unique=True)  # 0..9999; two people can't share a PIN
    slot: Mapped[int | None] = mapped_column(unique=True)  # the door's PIN slot

    __table_args__ = (
        CheckConstraint(f"pin BETWEEN 0 AND {registers.MAX_PIN}", name="pin_in_range"),
        CheckConstraint(f"slot BETWEEN 0 AND {registers.MAX_USERS - 1}", name="slot_in_range"),
        CheckConstraint("(pin IS NULL) = (slot IS NULL)", name="pin_has_a_slot"),
    )


def open_database(url: str) -> sessionmaker:
    """Connects to the database, creates the table if it is missing, and returns a session factory."""
    engine: Engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
