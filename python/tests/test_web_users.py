"""Saved users in the web backend, and their PINs kept in the door.

The backend's database is the source of truth: users are saved once, and the backend writes their
PINs into the door, also after the door lost them. These tests need PostgreSQL (see conftest.py).
"""

from __future__ import annotations

import threading
import time

import pytest

from door_master import EventCode, registers
from door_web.database import open_database
from door_web.door_sync import DoorSync

# ---- The door follows the saved users ---------------------------------------------------


def test_saved_pin_is_written_into_the_door_and_opens_it(web, door):
    """A saved user's PIN is written into the door and opens it"""
    assert door.get_pins() == [None] * registers.MAX_USERS  # before: a fresh door has no PINs
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    assert door.get_pin(anna["slot"]) == 1234  # after
    before = door.latest_event().seq
    door.enter_pin("1234")
    decisions = [event for event in door.events(since=before) if event.code == EventCode.ACCESS_GRANTED]
    assert [event.data for event in decisions] == [anna["slot"]]  # granted, for Anna's slot


def test_pin_with_leading_zero_opens_the_door(web, door):
    """A saved PIN that starts with zero opens the door too"""
    bob = web.add_user("Bob", pin="0042")
    web.sync_door()
    assert door.get_pin(bob["slot"]) == 42  # the door stores the number; the keypad needs 4 digits
    before = door.latest_event().seq
    door.enter_pin("0042")
    assert EventCode.ACCESS_GRANTED in [event.code for event in door.events(since=before)]


def test_door_gets_the_saved_pins_back_after_losing_them(web, door):
    """The door gets the saved PINs back after it lost them (like after a restart)"""
    web.add_user("Anna", pin="1234")
    web.add_user("Bob", pin="5678")
    web.sync_door()
    door.factory_reset()  # the door forgets every PIN, as after a power cut
    assert door.get_pins() == [None] * registers.MAX_USERS  # before
    assert web.sync_door() == 2
    assert sorted(pin for pin in door.get_pins() if pin is not None) == [1234, 5678]  # after


def test_pin_changed_behind_the_backends_back_is_put_back(web, door):
    """A PIN changed on the door by someone else is put back to the saved one"""
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    door.set_pin(anna["slot"], 9999)  # written over Modbus, not through the backend
    assert door.get_pin(anna["slot"]) == 9999  # before
    assert web.sync_door() == 1
    assert door.get_pin(anna["slot"]) == 1234  # after


def test_nothing_is_written_when_the_door_already_matches(web, door):
    """Nothing is written into the door when it already holds the saved PINs"""
    web.add_user("Anna", pin="1234")
    assert web.sync_door() == 1  # before: the first sync writes Anna's PIN
    assert web.sync_door() == 0  # after: the second finds nothing to do
    assert door.get_pins().count(1234) == 1


def test_changed_pin_replaces_the_old_one_in_the_door(web, door):
    """A changed PIN replaces the old one in the door, in the same slot"""
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    assert door.get_pin(anna["slot"]) == 1234  # before
    changed = web.change_user(anna, pin="4321")
    web.sync_door()
    assert changed["slot"] == anna["slot"]
    assert door.get_pin(anna["slot"]) == 4321  # after


def test_removed_pin_is_cleared_from_the_door_but_the_user_stays(web, door):
    """A removed PIN is cleared from the door, and the user stays saved without a PIN"""
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    assert door.get_pin(anna["slot"]) == 1234  # before
    changed = web.change_user(anna, pin=None)
    web.sync_door()
    assert door.get_pin(anna["slot"]) is None  # after
    assert changed["has_pin"] is False and changed["slot"] is None
    assert [user["name"] for user in web.users()] == ["Anna"]


def test_removed_user_pin_is_cleared_from_the_door(web, door):
    """Removing a user clears their PIN from the door"""
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    assert door.get_pin(anna["slot"]) == 1234  # before
    web.remove_user(anna)
    web.sync_door()
    assert door.get_pin(anna["slot"]) is None  # after
    assert web.users() == []


# ---- Rules about users (no door needed) ---------------------------------------------------


def test_users_survive_a_backend_restart(start_web_backend):
    """Saved users are still there after the backend restarts"""
    first = start_web_backend()
    first.add_user("Anna", role="admin", pin="1234")
    first.add_user("Bob")
    restarted = start_web_backend()  # a new backend on the same database
    users = restarted.users()
    assert [(user["name"], user["role"], user["has_pin"]) for user in users] == [
        ("Anna", "admin", True),
        ("Bob", "standard", False),
    ]


def test_a_pin_is_refused_when_all_door_slots_are_used(web_users):
    """A ninth PIN is refused when all eight door slots are used, but a user without a PIN is fine"""
    for number in range(registers.MAX_USERS):
        web_users.add_user(f"User {number}", pin=f"{1000 + number}")
    response = web_users.try_add_user("Ninth", pin="9999")
    assert response.status_code == 409
    assert "slots are in use" in response.json()["detail"]
    assert web_users.add_user("Ninth")["has_pin"] is False


def test_a_freed_slot_is_given_to_the_next_pin(web_users):
    """A slot freed by a removed PIN is given to the next user with a PIN"""
    anna = web_users.add_user("Anna", pin="1234")
    web_users.add_user("Bob", pin="5678")
    web_users.change_user(anna, pin=None)
    carol = web_users.add_user("Carol", pin="2468")
    assert carol["slot"] == anna["slot"]


def test_two_users_cant_share_a_pin(web_users):
    """Two users can't have the same PIN"""
    web_users.add_user("Anna", pin="1234")
    response = web_users.try_add_user("Bob", pin="1234")
    assert response.status_code == 409
    assert [user["name"] for user in web_users.users()] == ["Anna"]


def test_two_users_cant_share_a_name(web_users):
    """Two users can't have the same name"""
    web_users.add_user("Anna")
    response = web_users.try_add_user("Anna", pin="1234")
    assert response.status_code == 409
    assert len(web_users.users()) == 1


@pytest.mark.parametrize(
    "pin",
    ["123", "12345", "12a4", ""],
    ids=["3 digits", "5 digits", "a letter", "empty"],
)
def test_pin_must_be_exactly_four_digits(web_users, pin):
    """A PIN must be exactly four digits"""
    response = web_users.try_add_user("Anna", pin=pin)
    assert response.status_code == 422
    assert web_users.users() == []


def test_a_saved_pin_is_never_shown(web_users):
    """A saved PIN is never shown again: the backend only says whether a user has one"""
    anna = web_users.add_user("Anna", pin="4711")
    assert "pin" not in anna and anna["has_pin"] is True
    listed = web_users.users()
    assert "pin" not in listed[0]
    assert "4711" not in str(listed)


# ---- The background sync thread (a fake door, no device needed) ---------------------------


class FakeDoor:
    """Stands in for DoorClient with only what DoorSync uses. It can't be reached until `reachable` is set."""

    def __init__(self):
        self.pins: list[int | None] = [None] * registers.MAX_USERS
        self.reachable = threading.Event()

    def connect(self) -> FakeDoor:
        if not self.reachable.is_set():
            raise ConnectionError("the door is not reachable yet")
        return self

    def get_pins(self) -> list[int | None]:
        return list(self.pins)

    def set_pin(self, slot: int, pin: int | None) -> None:
        self.pins[slot] = pin

    def close(self) -> None:
        pass


@pytest.fixture
def fake_door():
    return FakeDoor()


@pytest.fixture
def background_sync(web_database, fake_door):
    """The backend's sync thread on this test's database, every 50 ms, with the fake door. Not started yet."""
    sessions = open_database(web_database)
    sync = DoorSync(sessions, fake_door.connect, interval_s=0.05)
    yield sync
    sync.stop()
    sessions.kw["bind"].dispose()


def wait_until(condition, timeout_s: float = 5.0) -> bool:
    """Polls a condition of the fake door or the sync status (no device involved, so no door.wait_for)."""
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_background_sync_reaches_the_door_once_it_is_reachable(start_web_backend, background_sync, fake_door):
    """The backend keeps trying, and writes the saved PINs once the door can be reached"""
    start_web_backend().add_user("Anna", pin="1234")
    background_sync.start()
    assert wait_until(lambda: background_sync.status.last_error is not None)
    assert background_sync.status.connected is False  # before: not reachable, and it says why
    assert "not reachable" in background_sync.status.last_error
    fake_door.reachable.set()
    assert wait_until(lambda: background_sync.status.syncs > 0)
    assert background_sync.status.connected is True  # after
    assert fake_door.pins.count(1234) == 1
