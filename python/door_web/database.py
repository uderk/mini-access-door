"""The saved users and their login sessions, in PostgreSQL.

The database is the source of truth for the door's PINs: the door keeps them only in RAM (they are
gone after a restart), so DoorSync writes them back from here.

A PIN is stored as it is, not hashed: the backend must be able to write it into the door again.
The API never returns it. A web password is stored only as an Argon2 hash.

The tables are made and changed by the migrations in door_web/migrations (Alembic), which
open_database() runs at every start: a new database gets every step, an existing one only the steps
it is missing, and its data stays.
"""

from __future__ import annotations

import datetime
import enum
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint, DateTime, Engine, Enum, ForeignKey, String, create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from door_master import registers

NAME_MAX_LENGTH = 40
USERNAME_PATTERN = r"^[a-z0-9._-]{3,32}$"  # login names: lowercase letters, digits, . _ -
FIRST_MIGRATION = "0001"  # the users table of PR #34, which create_all() made before migrations existed


class Base(DeclarativeBase):
    pass


class Role(enum.StrEnum):
    ADMIN = "admin"  # manages all users in the web app
    STANDARD = "standard"  # opens the door with a PIN; in the web app sees and changes only themselves


class User(Base):
    """A person. A user with a PIN holds one of the door's PIN slots; one without a PIN holds none.
    A user with a username and password can log in to the web app; one without can't."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), unique=True)
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="user_role", values_callable=lambda roles: [r.value for r in roles])
    )
    pin: Mapped[int | None] = mapped_column(unique=True)  # 0..9999; two people can't share a PIN
    slot: Mapped[int | None] = mapped_column(unique=True)  # the door's PIN slot
    username: Mapped[str | None] = mapped_column(String(32), unique=True)  # the login name
    password_hash: Mapped[str | None] = mapped_column(String(200))  # Argon2, never the password itself

    __table_args__ = (
        CheckConstraint(f"pin BETWEEN 0 AND {registers.MAX_PIN}", name="pin_in_range"),
        CheckConstraint(f"slot BETWEEN 0 AND {registers.MAX_USERS - 1}", name="slot_in_range"),
        CheckConstraint("(pin IS NULL) = (slot IS NULL)", name="pin_has_a_slot"),
        CheckConstraint("(username IS NULL) = (password_hash IS NULL)", name="login_has_a_password"),
    )

    @property
    def can_log_in(self) -> bool:
        return self.username is not None


class LoginSession(Base):
    """A logged-in browser. The browser's cookie holds a random token; only its SHA-256 is stored,
    so a copy of the database can't be used to log in. Deleting the user ends their sessions."""

    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))  # must come back in the X-CSRF-Token header
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))


def open_database(url: str) -> sessionmaker:
    """Connects to the database, brings its tables up to date, and returns a session factory."""
    engine: Engine = create_engine(url, pool_pre_ping=True)
    migrate(engine)
    return sessionmaker(engine, expire_on_commit=False)


def migrate(engine: Engine, target: str = "head") -> None:
    """Runs the missing migrations. A database made by PR #34 (create_all, no migration history) has
    the first migration's table already: it is marked as done, then the rest run."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        tables = inspect(connection)
        if tables.has_table("users") and not tables.has_table("alembic_version"):
            command.stamp(config, FIRST_MIGRATION)
        command.upgrade(config, target)
