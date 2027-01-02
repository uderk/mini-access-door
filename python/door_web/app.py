"""The web API: logins, saved users, and the state of the PIN sync to the door.

Start it with:  uvicorn door_web.app:app_from_environment --factory --port 8000
The interactive API documentation is then at http://localhost:8000/docs: log in with
POST /api/login, then paste the csrf_token from its answer into "Authorize" (X-CSRF-Token).

Who may do what:
- Not logged in: only POST /api/login.
- Everyone logged in: their own session (GET /api/session, POST /api/logout), and their own PIN and
  password (PATCH /api/me).
- Admins: all users (/api/users) and the door sync status.
Every request that changes something also needs the session's CSRF token (see auth.py).

Every change goes to the database first; then DoorSync is asked to bring the door in line.
A stored PIN never leaves the backend: the API only says whether a user has one.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, Security, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie, APIKeyHeader
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from . import auth, users
from .database import NAME_MAX_LENGTH, USERNAME_PATTERN, LoginSession, Role, User, open_database
from .door_sync import DoorSync, connect_to_target

log = logging.getLogger("web")

PIN_PATTERN = r"^[0-9]{4}$"  # exactly 4 digits 0-9, as typed on the keypad: "0042" is allowed
# ([0-9], not \d: pydantic's \d also accepts other scripts' digits, like Arabic-Indic ones)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}  # requests that change nothing need no CSRF token

Password = Annotated[str, Field(min_length=auth.PASSWORD_MIN_LENGTH, max_length=auth.PASSWORD_MAX_LENGTH)]
Username = Annotated[str, Field(pattern=USERNAME_PATTERN)]


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    role: Role = Role.STANDARD
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)
    username: Username | None = None  # with a password: the user can log in to the web app
    password: Password | None = None


class UserChange(BaseModel):
    """Only the fields that are sent change. "pin": null removes the PIN, "username": null removes the
    login. "password" sets a new one (the user is logged out everywhere)."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    role: Role | None = None
    pin: str | None = Field(default=None, pattern=PIN_PATTERN)
    username: Username | None = None
    password: Password | None = None


class MyChange(BaseModel):
    """A logged-in user's change to themselves. A new password needs the current one."""

    pin: str | None = Field(default=None, pattern=PIN_PATTERN)
    current_password: str | None = None
    new_password: Password | None = None


class UserOut(BaseModel):
    id: int
    name: str
    role: Role
    has_pin: bool
    slot: int | None  # the door's PIN slot, or None without a PIN
    username: str | None  # None: can't log in to the web app

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(
            id=user.id,
            name=user.name,
            role=user.role,
            has_pin=user.pin is not None,
            slot=user.slot,
            username=user.username,
        )


class LoginIn(BaseModel):
    username: str
    password: str


class SessionOut(BaseModel):
    user: UserOut
    csrf_token: str  # send it back in the X-CSRF-Token header with every change


class DoorSyncOut(BaseModel):
    connected: bool
    syncs: int
    slots_written: int
    last_error: str | None


def _database_session(request: Request) -> Iterator[Session]:
    """A database session for one request, closed after it (shared by the request's dependencies)."""
    with request.app.state.sessions() as session:
        yield session


Database = Annotated[Session, Depends(_database_session)]

# Declared as security schemes so /docs shows them under "Authorize".
_session_cookie = APIKeyCookie(name=auth.SESSION_COOKIE, auto_error=False)
_csrf_header = APIKeyHeader(name=auth.CSRF_HEADER, auto_error=False)


@dataclass
class Caller:
    """Who sent the request: their login session and user."""

    login: LoginSession
    user: User


def _caller(
    request: Request,
    db: Database,
    token: Annotated[str | None, Security(_session_cookie)],
    csrf_token: Annotated[str | None, Security(_csrf_header)],
) -> Caller:
    login = auth.find_session(db, token)
    if login is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "log in first")
    if request.method not in SAFE_METHODS and not auth.csrf_token_matches(login, csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"missing or wrong {auth.CSRF_HEADER} header")
    return Caller(login, db.get(User, login.user_id))


LoggedIn = Annotated[Caller, Depends(_caller)]


def _admin(caller: LoggedIn) -> Caller:
    if caller.user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only admins can do this")
    return caller


Admin = Annotated[Caller, Depends(_admin)]


def create_app(
    sessions: sessionmaker, sync: DoorSync, run_sync_thread: bool = True, secure_cookie: bool = False
) -> FastAPI:
    """The app for these users and this door. The tests pass run_sync_thread=False and sync themselves.
    secure_cookie: send the session cookie only over HTTPS (set it when the app is served over HTTPS)."""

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

    # ---- logging in and out ---------------------------------------------------------------
    @app.post("/api/login")
    def login(credentials: LoginIn, response: Response, db: Database) -> SessionOut:
        user = auth.authenticate(db, credentials.username, credentials.password)
        if user is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong username or password")
        token, session = auth.start_session(db, user)
        response.set_cookie(
            auth.SESSION_COOKIE,
            token,
            max_age=int(auth.SESSION_LIFETIME.total_seconds()),
            httponly=True,  # page scripts can't read it
            samesite="strict",  # not sent with requests that other sites start
            secure=secure_cookie,
        )
        return SessionOut(user=UserOut.of(user), csrf_token=session.csrf_token)

    @app.post("/api/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(caller: LoggedIn, response: Response, db: Database) -> None:
        db.delete(caller.login)
        db.commit()
        response.delete_cookie(auth.SESSION_COOKIE)

    @app.get("/api/session")
    def current_session(caller: LoggedIn) -> SessionOut:
        return SessionOut(user=UserOut.of(caller.user), csrf_token=caller.login.csrf_token)

    @app.patch("/api/me")
    def change_me(change: MyChange, caller: LoggedIn, db: Database) -> UserOut:
        changes = change.model_dump(exclude_unset=True)
        if "new_password" in changes:
            current = change.current_password or ""
            users.change_own_password(db, caller.user, current, change.new_password, caller.login)
        if "pin" in changes:
            users.change_own_pin(db, caller.user, change.pin)
            sync.request_sync()
        return UserOut.of(caller.user)

    # ---- managing users (admins) ----------------------------------------------------------
    @app.get("/api/users")
    def list_users(_admin: Admin, db: Database) -> list[UserOut]:
        return [UserOut.of(user) for user in users.list_users(db)]

    @app.post("/api/users", status_code=status.HTTP_201_CREATED)
    def add_user(new_user: UserIn, _admin: Admin, db: Database) -> UserOut:
        user = users.create_user(
            db, new_user.name, new_user.role, new_user.pin, username=new_user.username, password=new_user.password
        )
        sync.request_sync()
        return UserOut.of(user)

    @app.get("/api/users/{user_id}")
    def get_user(user_id: int, _admin: Admin, db: Database) -> UserOut:
        return UserOut.of(users.get_user(db, user_id))

    @app.patch("/api/users/{user_id}")
    def change_user(user_id: int, change: UserChange, _admin: Admin, db: Database) -> UserOut:
        changes = change.model_dump(exclude_unset=True)
        if changes.get("name", "") is None or ("role" in changes and changes["role"] is None):
            raise users.UserError("name and role can't be empty")
        if "password" in changes and changes["password"] is None:
            raise users.UserError('a password can\'t be empty: remove the login with "username": null')
        user = users.update_user(db, user_id, changes)
        sync.request_sync()
        return UserOut.of(user)

    @app.delete("/api/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_user(user_id: int, _admin: Admin, db: Database) -> None:
        users.delete_user(db, user_id)
        sync.request_sync()

    @app.get("/api/door/sync")
    def door_sync_status(_admin: Admin) -> DoorSyncOut:
        return DoorSyncOut(**vars(sync.status))

    return app


def app_from_environment() -> FastAPI:
    """The app configured by environment variables (used by uvicorn and the Docker image):
    DOOR_WEB_DATABASE_URL    e.g. postgresql+psycopg://door:door@127.0.0.1:5432/door
    DOOR_TARGET              the door, as in the tests: "host:port" or a serial port (default 127.0.0.1:5020)
    DOOR_FRAMING             "tcp" (default) or "rtu", for host:port targets
    DOOR_WEB_FIRST_ADMIN     the first admin's username and password, used only while no admin can
    DOOR_WEB_FIRST_PASSWORD  log in (see users.ensure_first_admin)
    DOOR_WEB_SECURE_COOKIE   "1": send the session cookie only over HTTPS
    """
    _show_backend_messages()
    database_url = os.environ.get("DOOR_WEB_DATABASE_URL")
    if not database_url:
        raise RuntimeError("set DOOR_WEB_DATABASE_URL, e.g. postgresql+psycopg://door:door@127.0.0.1:5432/door")
    target = os.environ.get("DOOR_TARGET", "127.0.0.1:5020")
    framing = os.environ.get("DOOR_FRAMING", "tcp")
    sessions = open_database(database_url)
    with sessions() as db:
        first_admin = os.environ.get("DOOR_WEB_FIRST_ADMIN")
        if users.ensure_first_admin(db, first_admin, os.environ.get("DOOR_WEB_FIRST_PASSWORD")):
            log.info("created the first admin %r", first_admin)
        elif users.admins_who_can_log_in(db) == 0:
            log.warning("no admin can log in: set DOOR_WEB_FIRST_ADMIN and DOOR_WEB_FIRST_PASSWORD (see .env.example)")
    secure_cookie = os.environ.get("DOOR_WEB_SECURE_COOKIE") == "1"
    sync = DoorSync(sessions, lambda: connect_to_target(target, framing))
    return create_app(sessions, sync, secure_cookie=secure_cookie)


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
