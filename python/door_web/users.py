"""The rules for saved users: adding, changing and removing them, their PINs and door slots, and
their web logins.

These functions only change the database. DoorSync then brings the door in line.

Login rules:
- A login is a username and a password, always together; usernames are unique.
- At least one admin must be able to log in, so the system can always be managed: the last one
  can't be removed, demoted, or lose their login.
- A new password, or a removed login, logs the user out everywhere (except, for their own change,
  the session they are using).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from door_master import registers

from . import auth
from .database import LoginSession, Role, User


class UserError(Exception):
    """A request that breaks a rule; `status` is the HTTP status the API answers with."""

    status = 400


class UserNotFound(UserError):
    status = 404


class UserConflict(UserError):
    status = 409


class UserForbidden(UserError):
    status = 403


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.name)))


def get_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise UserNotFound(f"no user with id {user_id}")
    return user


def create_user(
    session: Session,
    name: str,
    role: Role,
    pin: str | None,
    username: str | None = None,
    password: str | None = None,
) -> User:
    if (username is None) != (password is None):
        raise UserError("a login needs both a username and a password")
    with _saving(session):
        _check_name_is_free(session, name)
        user = User(name=name, role=role)
        session.add(user)
        if pin is not None:
            _give_pin(session, user, pin)
        if username is not None:
            _give_login(session, user, username, password)
    return user


def update_user(session: Session, user_id: int, changes: dict) -> User:
    """Applies the given changes: "name", "role", "pin" (None removes the PIN), "username" (None
    removes the login) and "password" (a new password, set by an admin)."""
    user = get_user(session, user_id)
    with _saving(session):
        _check_an_admin_remains(
            session,
            user,
            role_after=changes.get("role", user.role),
            can_log_in_after=changes.get("username", user.username) is not None,
        )
        if "name" in changes and changes["name"] != user.name:
            _check_name_is_free(session, changes["name"])
            user.name = changes["name"]
        if "role" in changes:
            user.role = changes["role"]
        if "pin" in changes:
            if changes["pin"] is None:
                user.pin = user.slot = None
            else:
                _give_pin(session, user, changes["pin"])
        if "username" in changes and changes["username"] is None:
            user.username = user.password_hash = None
            auth.end_sessions(session, user.id)
        elif "username" in changes or "password" in changes:
            username = changes.get("username", user.username)
            password = changes.get("password")
            if username is None or (password is None and user.password_hash is None):
                raise UserError("a login needs both a username and a password")
            _give_login(session, user, username, password)
    return user


def delete_user(session: Session, user_id: int) -> None:
    user = get_user(session, user_id)
    with _saving(session):
        _check_an_admin_remains(session, user, role_after=None, can_log_in_after=False)
        session.delete(user)


def change_own_pin(session: Session, user: User, pin: str | None) -> User:
    """A logged-in user sets or removes their own PIN (the same rules as for an admin)."""
    return update_user(session, user.id, {"pin": pin})


def change_own_password(session: Session, user: User, current: str, new: str, login: LoginSession) -> None:
    """A logged-in user changes their own password; the current one must be right. Their other
    sessions end, the one they are using stays."""
    if not auth.password_matches(user.password_hash, current):
        raise UserForbidden("the current password is wrong")
    with _saving(session):
        user.password_hash = auth.hash_password(new)
        auth.end_sessions(session, user.id, keep=login)


def ensure_first_admin(session: Session, username: str | None, password: str | None) -> bool:
    """Creates the first admin from DOOR_WEB_FIRST_ADMIN / DOOR_WEB_FIRST_PASSWORD, but only while no
    admin can log in. Returns whether it created one. Later changes to the two values do nothing."""
    if admins_who_can_log_in(session) or not username or not password:
        return False
    create_user(session, username, Role.ADMIN, None, username=username, password=password)
    return True


def door_pins(session: Session) -> list[int | None]:
    """What the door's PIN slots must hold, slot 0 first (None = empty)."""
    pins: list[int | None] = [None] * registers.MAX_USERS
    for user in session.scalars(select(User).where(User.slot.is_not(None))):
        pins[user.slot] = user.pin
    return pins


@contextmanager
def _saving(session: Session) -> Iterator[None]:
    """Runs one change and commits it, turning a unique-constraint clash into a 409.

    The checks run before the commit, so two requests at the same time can both pass them; then the
    database refuses the second one. That can happen at the commit or earlier, at any query inside
    the change: the session writes pending changes before it queries (autoflush). So the whole
    change runs in here, not only the commit. The database can't say which rule clashed, so the
    message is general. A rule broken in the checks themselves (UserError) passes through unchanged.
    """
    try:
        yield
        session.commit()
    except IntegrityError as error:
        session.rollback()
        message = "the name, username, PIN or door slot was just taken by another change: try again"
        raise UserConflict(message) from error
    except Exception:
        session.rollback()
        raise


def admins_who_can_log_in(session: Session, other_than: User | None = None) -> int:
    query = select(User).where(User.role == Role.ADMIN, User.username.is_not(None))
    if other_than is not None:
        query = query.where(User.id != other_than.id)
    return len(list(session.scalars(query)))


def _check_an_admin_remains(session: Session, user: User, role_after: Role | None, can_log_in_after: bool) -> None:
    """Refuses a change that would leave no admin who can log in."""
    is_admin_now = user.role == Role.ADMIN and user.username is not None
    still_admin = role_after == Role.ADMIN and can_log_in_after
    if is_admin_now and not still_admin and admins_who_can_log_in(session, other_than=user) == 0:
        raise UserConflict(f"{user.name} is the last admin who can log in: make another admin first")


def _give_login(session: Session, user: User, username: str, password: str | None) -> None:
    """Sets the username and, if given, a new password; a new password logs the user out everywhere."""
    holder = session.scalar(select(User).where(User.username == username))
    if holder is not None and holder is not user:
        raise UserConflict(f"the username {username!r} is taken")
    user.username = username
    if password is not None:
        user.password_hash = auth.hash_password(password)
        if user.id is not None:
            auth.end_sessions(session, user.id)


def _check_name_is_free(session: Session, name: str) -> None:
    if session.scalar(select(User).where(User.name == name)) is not None:
        raise UserConflict(f"a user named {name!r} already exists")


def _give_pin(session: Session, user: User, pin_text: str) -> None:
    """Sets the user's PIN ("0042": exactly 4 digits, as typed on the keypad) and gives them a slot."""
    pin = int(pin_text)
    holder = session.scalar(select(User).where(User.pin == pin))
    if holder is not None and holder is not user:
        raise UserConflict("another user already has this PIN")
    if user.slot is None:
        used = set(session.scalars(select(User.slot).where(User.slot.is_not(None))))
        free = [slot for slot in range(registers.MAX_USERS) if slot not in used]
        if not free:
            raise UserConflict(f"all {registers.MAX_USERS} door slots are in use: remove a PIN first")
        user.slot = free[0]
    user.pin = pin
