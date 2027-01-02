"""DoorSync: keeps the door's PIN slots equal to the saved users.

The database is the source of truth. One sync reads all PIN slots in one request and writes only
the slots that differ. It doesn't matter why the door differs: a restart (PINs live in RAM), a
factory reset, or someone who wrote a PIN over Modbus. The next sync puts the saved PINs back.

In the running backend a background thread syncs every `interval_s` and right after each change.
The tests call sync_once() themselves, so they don't wait for a thread.

The backend is the door's only Modbus master: a serial port (Wokwi, the Mega) allows one client.
Only DoorSync uses the connection today; its lock keeps sync_once() and stop() apart. An API
endpoint that talks to the door later must take the same lock.

The connection is dropped only when the link itself failed (no answer, or it can't connect).
When the door answered with a Modbus exception, the link is fine and stays open: reopening a
serial port resets the Mega (DTR), and the reset would wipe its PINs again.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from pymodbus.exceptions import ConnectionException, ModbusIOException
from sqlalchemy.orm import sessionmaker

from door_master import DoorClient, DoorError
from door_master.targets import is_serial_target

from .users import door_pins

log = logging.getLogger("web")


@dataclass
class SyncStatus:
    connected: bool = False
    syncs: int = 0  # successful syncs since the backend started
    slots_written: int = 0  # PIN slots corrected since the backend started
    last_error: str | None = None


def connect_to_target(target: str, framing: str = "tcp") -> DoorClient:
    """Opens a connection to DOOR_TARGET: "host:port" (TCP) or a serial port (always RTU)."""
    if is_serial_target(target):
        client = DoorClient(serial_url=target)
    else:
        host, port = target.rsplit(":", 1)
        client = DoorClient(host, int(port), framing=framing)
    if not client.connect():
        client.close()  # release whatever a half-done connect opened; DoorSync retries every second
        raise ConnectionError(f"cannot connect to the door at {target}")
    return client


def _link_failed(error: Exception) -> bool:
    """True when the connection itself is broken, False when the door answered with a refusal."""
    if isinstance(error, DoorError):
        return error.exception_code is None  # with a Modbus exception code, the door did answer
    return isinstance(error, ConnectionException | ModbusIOException | OSError)


class DoorSync:
    def __init__(self, sessions: sessionmaker, connect: Callable[[], DoorClient], interval_s: float = 1.0):
        self._sessions = sessions
        self._connect = connect
        self._interval_s = interval_s
        self._door: DoorClient | None = None
        self._lock = threading.Lock()
        self._wake_up = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = SyncStatus()

    def sync_once(self) -> int:
        """Brings the door's PIN slots in line with the database; returns how many slots it wrote.
        Connects first if needed. It raises on any error and records it in status.last_error; only a
        broken link also drops the connection."""
        try:
            with self._sessions() as session:
                wanted = door_pins(session)
        except Exception as error:  # the database is unreachable: the door connection is fine
            self.status.last_error = f"database: {error}"
            raise
        with self._lock:
            try:
                if self._door is None:
                    self._door = self._connect()
                    self.status.connected = True
                written = 0
                for slot, (actual, pin) in enumerate(zip(self._door.get_pins(), wanted, strict=True)):
                    if actual != pin:
                        self._door.set_pin(slot, pin)
                        written += 1
            except Exception as error:
                self.status.last_error = str(error) or type(error).__name__
                if _link_failed(error):
                    self._forget_connection()
                raise
        self.status.syncs += 1
        self.status.slots_written += written
        self.status.last_error = None
        if written:
            log.info("door sync: wrote %d PIN slot(s)", written)
        return written

    def request_sync(self) -> None:
        """Asks the background thread to sync now instead of at the next interval."""
        self._wake_up.set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="door-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake_up.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        with self._lock:
            if self._door is not None:
                self._door.close()
                self._door = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sync_once()
            except Exception as error:  # the door or the database is unreachable: try again later
                log.warning("door sync failed: %s", error)
            self._wake_up.wait(self._interval_s)
            self._wake_up.clear()

    def _forget_connection(self) -> None:
        self.status.connected = False
        if self._door is not None:
            with contextlib.suppress(Exception):  # closing a broken connection may fail too; it is dropped anyway
                self._door.close()
            self._door = None
