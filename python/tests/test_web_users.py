"""Saved users in the web backend, and their PINs kept in the door.

The backend's database is the source of truth: users are saved once, and the backend writes their
PINs into the door, also after the door lost them. These tests need PostgreSQL (see conftest.py).
"""

from __future__ import annotations

import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient
from pymodbus.exceptions import ModbusIOException
from sqlalchemy.exc import OperationalError

from door_master import DoorError, EventCode, State, registers
from door_web import app as app_module
from door_web import door_sync, users
from door_web.app import create_app
from door_web.database import NAME_MAX_LENGTH, open_database
from door_web.door_sync import DoorSync

# ---- The door follows the saved users ---------------------------------------------------


def test_saved_pin_is_written_into_the_door_and_opens_it(web, door):
    """A saved user's PIN is written into the door and opens it"""
    assert door.get_pins() == [None] * registers.MAX_USERS  # before: a fresh door has no PINs
    anna = web.add_user("Anna", pin="1234")
    web.sync_door()
    assert door.get_pin(anna["slot"]) == 1234  # after
    door.set_config("unlock_time_s", 3)  # not FAST_CONFIG's 1 s: the UNLOCKED check must not race the relock
    assert door.state() == State.LOCKED  # before the PIN
    before = door.latest_event().seq
    door.enter_pin("1234")
    assert door.state() == State.UNLOCKED  # after: the door opened
    decisions = [event for event in door.events(since=before) if event.code == EventCode.ACCESS_GRANTED]
    assert [event.data for event in decisions] == [anna["slot"]]  # granted, for Anna's slot


def test_pin_with_leading_zero_opens_the_door(web, door):
    """A saved PIN that starts with zero opens the door too"""
    bob = web.add_user("Bob", pin="0042")
    assert door.get_pin(bob["slot"]) is None  # before: saved, not yet in the door
    web.sync_door()
    assert door.get_pin(bob["slot"]) == 42  # the door stores the number; the keypad needs 4 digits
    door.set_config("unlock_time_s", 3)  # not FAST_CONFIG's 1 s: the UNLOCKED check must not race the relock
    assert door.state() == State.LOCKED  # before the PIN
    before = door.latest_event().seq
    door.enter_pin("0042")
    assert door.state() == State.UNLOCKED  # after: the door opened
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
    assert [user["name"] for user in first.users()] == ["Anna", "Bob"]  # before the restart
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
    before = web_users.users()
    assert len(before) == registers.MAX_USERS and all(user["has_pin"] for user in before)  # all slots used
    response = web_users.try_add_user("Ninth", pin="9999")
    assert response.status_code == 409
    assert "slots are in use" in response.json()["detail"]
    assert "Ninth" not in [user["name"] for user in web_users.users()]  # after: not saved
    assert web_users.add_user("Ninth")["has_pin"] is False


def test_a_freed_slot_is_given_to_the_next_pin(web_users):
    """A slot freed by a removed PIN is given to the next user with a PIN"""
    anna = web_users.add_user("Anna", pin="1234")
    web_users.add_user("Bob", pin="5678")
    assert anna["slot"] is not None  # before: Anna holds a slot
    assert web_users.change_user(anna, pin=None)["slot"] is None  # after: her slot is free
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
    ["123", "12345", "12a4", "", "\u0660\u0660\u0664\u0662"],
    ids=["3 digits", "5 digits", "a letter", "empty", "Arabic-Indic digits"],
)
def test_pin_must_be_exactly_four_digits(web_users, pin):
    """A PIN must be exactly four digits"""
    assert web_users.users() == []  # before
    response = web_users.try_add_user("Anna", pin=pin)
    assert response.status_code == 422
    assert web_users.users() == []


@pytest.mark.parametrize(
    "name",
    ["", "x" * (NAME_MAX_LENGTH + 1)],
    ids=["empty name", f"{NAME_MAX_LENGTH + 1} characters"],
)
def test_name_must_be_1_to_40_characters(web_users, name):
    """A new user's name must have 1 to 40 characters"""
    assert web_users.users() == []  # before
    response = web_users.try_add_user(name)
    assert response.status_code == 422
    assert web_users.users() == []


@pytest.mark.parametrize(
    "name",
    ["", "x" * (NAME_MAX_LENGTH + 1)],
    ids=["empty name", f"{NAME_MAX_LENGTH + 1} characters"],
)
def test_a_new_name_must_be_1_to_40_characters(web_users, name):
    """A user can only be renamed to a name of 1 to 40 characters"""
    anna = web_users.add_user("Anna")
    response = web_users.try_change_user(anna, name=name)
    assert response.status_code == 422
    assert web_users.get_user(anna)["name"] == "Anna"  # unchanged


def test_a_saved_pin_is_never_shown(web_users):
    """A saved PIN is never shown again: the backend only says whether a user has one"""
    anna = web_users.add_user("Anna", pin="4711")
    assert "pin" not in anna and anna["has_pin"] is True
    listed = web_users.users()
    assert "pin" not in listed[0]
    assert "4711" not in str(listed)


def test_a_user_can_be_looked_up(web_users):
    """A saved user can be looked up on their own"""
    anna = web_users.add_user("Anna", role="admin", pin="1234")
    found = web_users.get_user(anna)
    assert (found["name"], found["role"], found["has_pin"]) == ("Anna", "admin", True)


def test_an_unknown_user_is_not_found(web_users):
    """Looking up, changing or removing a user who doesn't exist answers: not found"""
    assert web_users.users() == []  # before: nobody is saved
    assert web_users.try_get_user(4711).status_code == 404
    assert web_users.try_change_user({"id": 4711, "name": "nobody"}, name="Anna").status_code == 404
    assert web_users.try_remove_user({"id": 4711, "name": "nobody"}).status_code == 404
    assert web_users.users() == []  # after: nothing was created


def test_a_user_can_be_renamed_and_given_another_role(web_users):
    """A user can be renamed and given another role, and keeps their PIN"""
    anna = web_users.add_user("Anna", pin="1234")
    assert (anna["name"], anna["role"]) == ("Anna", "standard")  # before
    web_users.change_user(anna, name="Anna Maria", role="admin")
    changed = web_users.get_user(anna)
    assert (changed["name"], changed["role"]) == ("Anna Maria", "admin")  # after
    assert (changed["has_pin"], changed["slot"]) == (True, anna["slot"])


@pytest.mark.parametrize("field", ["name", "role"], ids=["empty name", "empty role"])
def test_name_and_role_cant_be_emptied(web_users, field):
    """A user's name and role can't be emptied"""
    anna = web_users.add_user("Anna")
    response = web_users.try_change_user(anna, **{field: None})
    assert response.status_code == 400
    assert web_users.get_user(anna)[field] == anna[field]  # unchanged


def test_renaming_to_a_taken_name_is_refused(web_users):
    """A user can't be renamed to the name of another user"""
    web_users.add_user("Anna")
    bob = web_users.add_user("Bob")
    response = web_users.try_change_user(bob, name="Anna")
    assert response.status_code == 409
    assert web_users.get_user(bob)["name"] == "Bob"  # unchanged


def test_changing_to_a_taken_pin_is_refused(web_users):
    """A user's PIN can't be changed to the PIN of another user"""
    web_users.add_user("Anna", pin="1234")
    bob = web_users.add_user("Bob", pin="5678")
    response = web_users.try_change_user(bob, pin="1234")
    assert response.status_code == 409
    assert web_users.get_user(bob)["slot"] == bob["slot"]  # unchanged, still with his own PIN


def test_giving_a_pin_is_refused_when_all_door_slots_are_used(web_users):
    """A user without a PIN can't get one while all eight door slots are used"""
    for number in range(registers.MAX_USERS):
        web_users.add_user(f"User {number}", pin=f"{1000 + number}")
    ninth = web_users.add_user("Ninth")
    response = web_users.try_change_user(ninth, pin="9999")
    assert response.status_code == 409
    assert web_users.get_user(ninth)["has_pin"] is False  # unchanged


@pytest.mark.parametrize("pin", [None, "1234"], ids=["without a PIN", "with a PIN"])
def test_a_clash_found_only_by_the_database_answers_conflict(web_users, monkeypatch, pin):
    """Two new users with the same name at the same time end in "conflict", not a server error"""
    web_users.add_user("Anna")
    # Two requests at the same time can both pass the name check before either commits. Skipping the
    # check sets up the second request's situation: only the database's unique rule stops it. With a
    # PIN, the database sees the clash earlier, at the PIN check's query (autoflush), not at the commit.
    monkeypatch.setattr(users, "_check_name_is_free", lambda session, name: None)
    response = web_users.try_add_user("Anna", pin=pin)
    assert response.status_code == 409
    assert [(user["name"], user["has_pin"]) for user in web_users.users()] == [("Anna", False)]


def test_a_rename_clash_found_only_by_the_database_answers_conflict(web_users, monkeypatch):
    """Renaming to a name just taken by another change ends in "conflict", not a server error"""
    web_users.add_user("Anna")
    bob = web_users.add_user("Bob")
    monkeypatch.setattr(users, "_check_name_is_free", lambda session, name: None)  # as in the test above
    response = web_users.try_change_user(bob, name="Anna", pin="1234")
    assert response.status_code == 409
    assert (web_users.get_user(bob)["name"], web_users.get_user(bob)["has_pin"]) == ("Bob", False)  # unchanged


def test_sync_status_shows_the_door_connection(web, door):
    """The backend shows whether it reaches the door and how many PIN slots it corrected"""
    web.add_user("Anna", pin="1234")
    before = web.door_sync_status()
    assert (before["connected"], before["syncs"], before["slots_written"]) == (False, 0, 0)
    web.sync_door()
    after = web.door_sync_status()
    assert (after["connected"], after["syncs"], after["slots_written"]) == (True, 1, 1)
    assert after["last_error"] is None
    assert door.get_pins().count(1234) == 1


# ---- The background sync thread (a fake door, no device needed) ---------------------------


class FakeDoor:
    """Stands in for DoorClient with only what DoorSync uses. It can't be reached until `reachable` is set."""

    def __init__(self):
        self.pins: list[int | None] = [None] * registers.MAX_USERS
        self.reachable = threading.Event()
        self.connects = 0
        self.refuse_writes = False  # answer every write with a Modbus exception, like a door that says no
        self.link_broken = False  # no answer at all, like an unplugged cable

    def connect(self) -> FakeDoor:
        if not self.reachable.is_set():
            raise ConnectionError("the door is not reachable yet")
        self.connects += 1
        return self

    def get_pins(self) -> list[int | None]:
        if self.link_broken:
            raise ModbusIOException("no response received")
        return list(self.pins)

    def set_pin(self, slot: int, pin: int | None) -> None:
        if self.refuse_writes:
            raise DoorError("write holding register refused", registers.ModbusExceptionCode.SERVER_DEVICE_FAILURE)
        self.pins[slot] = pin

    def close(self) -> None:
        pass


@pytest.fixture
def fake_door():
    return FakeDoor()


@pytest.fixture
def sessions(web_database):
    """Database sessions on this test's database, for tests that build DoorSync or the app themselves."""
    factory = open_database(web_database)
    yield factory
    factory.kw["bind"].dispose()


@pytest.fixture
def background_sync(sessions, fake_door):
    """The backend's sync thread on this test's database, every 50 ms, with the fake door. Not started yet."""
    sync = DoorSync(sessions, fake_door.connect, interval_s=0.05)
    yield sync
    sync.stop()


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


def test_a_refused_write_keeps_the_connection(start_web_backend, background_sync, fake_door):
    """When the door refuses a write, the backend reports it but keeps the connection open"""
    start_web_backend().add_user("Anna", pin="1234")
    fake_door.reachable.set()
    fake_door.refuse_writes = True
    assert (background_sync.status.connected, background_sync.status.last_error) == (False, None)  # before
    with pytest.raises(DoorError):
        background_sync.sync_once()
    assert background_sync.status.connected is True  # after: the door answered, so the link is fine
    assert "refused" in background_sync.status.last_error
    fake_door.refuse_writes = False
    assert fake_door.pins.count(1234) == 0  # before the next sync: the refused PIN isn't there
    background_sync.sync_once()
    assert fake_door.connects == 1  # no reconnect (on the Mega, reopening the port resets the board)
    assert fake_door.pins.count(1234) == 1


def test_a_database_error_shows_in_the_sync_status(fake_door):
    """When the database can't be reached, the sync status says so"""

    def unreachable_database():
        raise OperationalError("SELECT", {}, ConnectionError("connection refused"))

    fake_door.reachable.set()
    sync = DoorSync(unreachable_database, fake_door.connect)
    assert sync.status.last_error is None  # before
    with pytest.raises(OperationalError):
        sync.sync_once()
    assert sync.status.last_error.startswith("database:")  # after
    assert fake_door.connects == 0  # the door was not touched


def test_a_broken_link_drops_the_connection_and_reconnects(start_web_backend, background_sync, fake_door):
    """When the door stops answering, the backend drops the connection and connects again later"""
    start_web_backend().add_user("Anna", pin="1234")
    fake_door.reachable.set()
    background_sync.sync_once()
    assert (background_sync.status.connected, fake_door.connects) == (True, 1)  # before
    fake_door.link_broken = True
    with pytest.raises(ModbusIOException):
        background_sync.sync_once()
    assert background_sync.status.connected is False  # after: the connection is dropped
    fake_door.link_broken = False
    fake_door.pins = [None] * registers.MAX_USERS  # the door came back empty, as after a reset
    background_sync.sync_once()
    assert (background_sync.status.connected, fake_door.connects) == (True, 2)  # a new connection
    assert fake_door.pins.count(1234) == 1


@pytest.fixture
def slow_sync(sessions, fake_door):
    """The backend's sync thread on this test's database, syncing only once a minute, with the fake
    door reachable. Not started yet."""
    fake_door.reachable.set()
    sync = DoorSync(sessions, fake_door.connect, interval_s=60)
    yield sync
    sync.stop()


def test_a_change_reaches_the_door_right_away(start_web_backend, slow_sync, fake_door):
    """A saved change reaches the door right away, without waiting for the next regular sync"""
    web = start_web_backend(sync=slow_sync)
    slow_sync.start()
    assert wait_until(lambda: slow_sync.status.syncs == 1)  # before: the first sync ran at the start
    web.add_user("Anna", pin="1234")
    assert wait_until(lambda: fake_door.pins.count(1234) == 1, timeout_s=5)  # after: well before the 60 s


class RecordingClient:
    """Stands in for DoorClient in connect_to_target: records how it was made, and closed."""

    connects = True  # what connect() answers

    def __init__(self, host=None, port=None, framing="tcp", serial_url=None):
        self.made_with = {"host": host, "port": port, "framing": framing, "serial_url": serial_url}
        self.closed = False

    def connect(self) -> bool:
        return self.connects

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("target", "made_with"),
    [
        ("simulator:5020", {"host": "simulator", "port": 5020, "framing": "rtu", "serial_url": None}),
        (
            "rfc2217://localhost:4000",
            {"host": None, "port": None, "framing": "tcp", "serial_url": "rfc2217://localhost:4000"},
        ),
        ("COM3", {"host": None, "port": None, "framing": "tcp", "serial_url": "COM3"}),
    ],
    ids=["host and port", "Wokwi serial URL", "serial port name"],
)
def test_the_backend_connects_to_the_kind_of_door_it_is_given(monkeypatch, target, made_with):
    """The backend connects over TCP or a serial port, depending on the door it is given"""
    monkeypatch.setattr(door_sync, "DoorClient", RecordingClient)
    client = door_sync.connect_to_target(target, framing="rtu")
    assert client.made_with == made_with
    assert client.closed is False


def test_a_failed_connection_is_closed_and_reported(monkeypatch):
    """When the door can't be reached, the half-open connection is closed and the error says where"""
    monkeypatch.setattr(door_sync, "DoorClient", RecordingClient)
    monkeypatch.setattr(RecordingClient, "connects", False)
    closed_clients = []
    monkeypatch.setattr(RecordingClient, "close", lambda self: closed_clients.append(self))
    with pytest.raises(ConnectionError, match="simulator:5020"):
        door_sync.connect_to_target("simulator:5020")
    assert len(closed_clients) == 1  # the client was closed


# ---- The backend as Docker runs it -------------------------------------------------------


@pytest.fixture
def web_logger_restored():
    """app_from_environment() changes the process-wide "web" logger (its level, and a handler that
    prints to the console). This puts both back after the test, so later tests in the same process
    aren't affected (rule 11)."""
    web_log = logging.getLogger("web")
    level, handlers = web_log.level, list(web_log.handlers)
    yield
    for handler in web_log.handlers:
        if handler not in handlers:
            web_log.removeHandler(handler)
    web_log.setLevel(level)


@pytest.fixture
def built_apps(web_logger_restored):
    """Apps built by a test through app_from_environment(); their database connections are closed,
    and the "web" logger is put back, after it."""
    apps = []
    yield apps
    for app in apps:
        app.state.sessions.kw["bind"].dispose()


def sync_thread_running() -> bool:
    return any(thread.name == "door-sync" and thread.is_alive() for thread in threading.enumerate())


def test_the_running_backend_starts_and_stops_its_sync_thread(sessions, background_sync, fake_door):
    """The backend starts syncing the door when it starts, and stops when it stops"""
    fake_door.reachable.set()
    app = create_app(sessions, background_sync)  # as Docker runs it: with its own sync thread
    assert not sync_thread_running()  # before the start
    with TestClient(app):
        assert wait_until(lambda: background_sync.status.syncs > 0)  # started: it has synced
        assert sync_thread_running()
    assert not sync_thread_running()  # after the stop


def test_building_the_backend_twice_shows_its_messages_once(monkeypatch, web_database, built_apps):
    """Building the backend again doesn't make it print every message twice"""
    monkeypatch.setenv("DOOR_WEB_DATABASE_URL", web_database)
    built_apps.append(app_module.app_from_environment())
    ours = [handler for handler in logging.getLogger("web").handlers if getattr(handler, "door_web", False)]
    assert len(ours) == 1  # before the second build
    built_apps.append(app_module.app_from_environment())
    ours = [handler for handler in logging.getLogger("web").handlers if getattr(handler, "door_web", False)]
    assert len(ours) == 1  # after: still one


def test_the_backend_needs_a_database_address(monkeypatch, web_logger_restored):
    """Without a database address the backend refuses to start and says what to set"""
    monkeypatch.delenv("DOOR_WEB_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DOOR_WEB_DATABASE_URL"):
        app_module.app_from_environment()


@pytest.mark.parametrize(
    ("environment", "door"),
    [
        ({}, ("127.0.0.1:5020", "tcp")),
        ({"DOOR_TARGET": "simulator:5020", "DOOR_FRAMING": "rtu"}, ("simulator:5020", "rtu")),
    ],
    ids=["defaults", "door from the environment"],
)
def test_the_backend_reads_its_door_from_the_environment(monkeypatch, web_database, built_apps, environment, door):
    """The backend connects to the door named by its environment, or to the local simulator by default"""
    monkeypatch.setenv("DOOR_WEB_DATABASE_URL", web_database)
    monkeypatch.delenv("DOOR_TARGET", raising=False)
    monkeypatch.delenv("DOOR_FRAMING", raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    asked_for = []

    def recording_connect(target, framing):
        asked_for.append((target, framing))
        raise ConnectionError("not connecting in this test")

    monkeypatch.setattr(app_module, "connect_to_target", recording_connect)
    app = app_module.app_from_environment()
    built_apps.append(app)
    with pytest.raises(ConnectionError):
        app.state.sync.sync_once()
    assert asked_for == [door]
