"""The web API: saved users, and the state of the PIN sync to the door.

Start it with:  uvicorn door_web.app:app_from_environment --factory --port 8000
The interactive API documentation is then at http://localhost:8000/docs.

Every change goes to the database first; then DoorSync is asked to bring the door in line.
A stored PIN never leaves the backend: the API only says whether a user has one.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from . import users
from .database import NAME_MAX_LENGTH, Role, User, open_database
from .door_sync import DoorSync, connect_to_target

PIN_PATTERN = r"^[0-9]{4}$"  # exactly 4 digits 0-9, as typed on the keypad: "0042" is allowed
# ([0-9], not \d: pydantic's \d also accepts other scripts' digits, like Arabic-Indic ones)


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    role: Role = Role.STANDARD
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)


class UserChange(BaseModel):
    """Only the fields that are sent change. "pin": null removes the PIN."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    role: Role | None = None
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)


class UserOut(BaseModel):
    id: int
    name: str
    role: Role
    has_pin: bool
    slot: int | None  # the door's PIN slot, or None without a PIN

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(id=user.id, name=user.name, role=user.role, has_pin=user.pin is not None, slot=user.slot)


class DoorSyncOut(BaseModel):
    connected: bool
    syncs: int
    slots_written: int
    last_error: str | None


def _database_session(request: Request) -> Iterator[Session]:
    """A database session for one request, closed after it."""
    with request.app.state.sessions() as session:
        yield session


Database = Annotated[Session, Depends(_database_session)]


def create_app(sessions: sessionmaker, sync: DoorSync, run_sync_thread: bool = True) -> FastAPI:
    """The app for these users and this door. The tests pass run_sync_thread=False and sync themselves."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if run_sync_thread:
            sync.start()
        yield
        if run_sync_thread:
            sync.stop()

    app = FastAPI(title="Mini access door", lifespan=lifespan)
    app.state.sessions = sessions
    app.state.sync = sync

    @app.exception_handler(users.UserError)
    async def user_error(_request: Request, error: users.UserError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    @app.get("/api/users")
    def list_users(db: Database) -> list[UserOut]:
        return [UserOut.of(user) for user in users.list_users(db)]

    @app.post("/api/users", status_code=status.HTTP_201_CREATED)
    def add_user(new_user: UserIn, db: Database) -> UserOut:
        user = users.create_user(db, new_user.name, new_user.role, new_user.pin)
        sync.request_sync()
        return UserOut.of(user)

    @app.get("/api/users/{user_id}")
    def get_user(user_id: int, db: Database) -> UserOut:
        return UserOut.of(users.get_user(db, user_id))

    @app.patch("/api/users/{user_id}")
    def change_user(user_id: int, change: UserChange, db: Database) -> UserOut:
        changes = change.model_dump(exclude_unset=True)
        if changes.get("name", "") is None or ("role" in changes and changes["role"] is None):
            raise users.UserError("name and role can't be empty")
        user = users.update_user(db, user_id, changes)
        sync.request_sync()
        return UserOut.of(user)

    @app.delete("/api/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_user(user_id: int, db: Database) -> None:
        users.delete_user(db, user_id)
        sync.request_sync()

    @app.get("/api/door/sync")
    def door_sync_status() -> DoorSyncOut:
        return DoorSyncOut(**vars(sync.status))

    return app


def app_from_environment() -> FastAPI:
    """The app configured by environment variables (used by uvicorn and the Docker image):
    DOOR_WEB_DATABASE_URL  e.g. postgresql+psycopg://door:door@127.0.0.1:5432/door
    DOOR_TARGET            the door, as in the tests: "host:port" or a serial port (default 127.0.0.1:5020)
    DOOR_FRAMING           "tcp" (default) or "rtu", for host:port targets
    """
    _show_backend_messages()
    database_url = os.environ.get("DOOR_WEB_DATABASE_URL")
    if not database_url:
        raise RuntimeError("set DOOR_WEB_DATABASE_URL, e.g. postgresql+psycopg://door:door@127.0.0.1:5432/door")
    target = os.environ.get("DOOR_TARGET", "127.0.0.1:5020")
    framing = os.environ.get("DOOR_FRAMING", "tcp")
    sessions = open_database(database_url)
    return create_app(sessions, DoorSync(sessions, lambda: connect_to_target(target, framing)))


def _show_backend_messages() -> None:
    """The backend's own messages (e.g. "door sync: wrote 2 PIN slot(s)") in the container log. Not the
    door's: DoorClient logs every request, and the sync reads the door every second. Only one handler,
    however often the app is built: a second one would print every message twice."""
    web_log = logging.getLogger("web")
    web_log.setLevel(logging.INFO)
    if not any(getattr(handler, "door_web", False) for handler in web_log.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.door_web = True  # marks the handler as ours
        web_log.addHandler(handler)
