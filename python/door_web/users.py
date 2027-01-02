"""The rules for saved users: adding, changing and removing them, and which PIN goes in which slot.

These functions only change the database. DoorSync then brings the door in line.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from door_master import registers

from .database import Role, User


class UserError(Exception):
    """A request that breaks a rule; `status` is the HTTP status the API answers with."""

    status = 400


class UserNotFound(UserError):
    status = 404


class UserConflict(UserError):
    status = 409


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.name)))


def get_user(session: Session, user_id: int) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise UserNotFound(f"no user with id {user_id}")
    return user


def create_user(session: Session, name: str, role: Role, pin: str | None) -> User:
    with _saving(session):
        _check_name_is_free(session, name)
        user = User(name=name, role=role)
        session.add(user)
        if pin is not None:
            _give_pin(session, user, pin)
    return user


def update_user(session: Session, user_id: int, changes: dict) -> User:
    """Applies the given changes: "name", "role", and "pin" (None removes the PIN)."""
    user = get_user(session, user_id)
    with _saving(session):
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
    return user


def delete_user(session: Session, user_id: int) -> None:
    session.delete(get_user(session, user_id))
    session.commit()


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
        raise UserConflict("the name, PIN or door slot was just taken by another change: try again") from error
    except Exception:
        session.rollback()
        raise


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
