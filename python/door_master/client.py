"""DoorClient: a Modbus master that speaks the door's language.

Tests and the CLI use this class instead of raw register numbers, so a test
reads like "enter PIN 1234" instead of "write 0x31 to holding register 100".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from pymodbus.client import ModbusTcpClient

from . import registers as r


class DoorError(Exception):
    """The device answered with a Modbus exception, or did not answer."""

    def __init__(self, message: str, exception_code: int | None = None):
        super().__init__(message)
        self.exception_code = exception_code


@dataclass(frozen=True)
class Event:
    seq: int
    code: r.EventCode
    data: int

    def __str__(self) -> str:
        text = f"#{self.seq:<5} {self.code.name}"
        if self.data != r.NO_DATA:
            text += f" data={self.data}"
        return text


@dataclass(frozen=True)
class Status:
    state: r.State
    lock_engaged: bool
    door_open: bool
    locked_out: bool
    led_green: bool
    led_red: bool
    failed_attempts: int
    event_seq: int


class DoorClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 5020, timeout: float = 2.0):
        self._client = ModbusTcpClient(host, port=port, timeout=timeout, retries=1)

    # ---- connection --------------------------------------------------------
    def connect(self) -> bool:
        return self._client.connect()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "DoorClient":
        if not self.connect():
            raise DoorError("cannot connect to the door")
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- low level ---------------------------------------------------------
    @staticmethod
    def _check(result, what: str):
        if result.isError():
            code = getattr(result, "exception_code", None)
            raise DoorError(f"{what} failed: {result}", code)
        return result

    def read_input_registers(self, address: int, count: int = 1) -> list[int]:
        rr = self._client.read_input_registers(address, count=count)
        return self._check(rr, f"read IR {address}+{count}").registers

    def read_holding_registers(self, address: int, count: int = 1) -> list[int]:
        rr = self._client.read_holding_registers(address, count=count)
        return self._check(rr, f"read HR {address}+{count}").registers

    def write_register(self, address: int, value: int) -> None:
        self._check(self._client.write_register(address, value), f"write HR {address}")

    def write_registers(self, address: int, values: list[int]) -> None:
        self._check(self._client.write_registers(address, values), f"write HR {address}+")

    def read_discrete_inputs(self, address: int, count: int = 1) -> list[bool]:
        rr = self._client.read_discrete_inputs(address, count=count)
        return self._check(rr, f"read DI {address}+{count}").bits[:count]

    def write_coil(self, address: int, value: bool) -> None:
        self._check(self._client.write_coil(address, value), f"write coil {address}")

    # ---- device level ------------------------------------------------------
    def firmware_version(self) -> int:
        return self.read_input_registers(r.IR_FW_VERSION)[0]

    def status(self) -> Status:
        ir = self.read_input_registers(r.IR_STATE, 3)  # state, failed attempts, event seq
        di = self.read_discrete_inputs(0, r.DI_COUNT)
        return Status(
            state=r.State(ir[0]),
            failed_attempts=ir[1],
            event_seq=ir[2],
            lock_engaged=di[r.DI_LOCK_ENGAGED],
            door_open=di[r.DI_DOOR_OPEN],
            locked_out=di[r.DI_LOCKED_OUT],
            led_green=di[r.DI_LED_GREEN],
            led_red=di[r.DI_LED_RED],
        )

    def state(self) -> r.State:
        return r.State(self.read_input_registers(r.IR_STATE)[0])

    def set_pin(self, slot: int, pin: int | None) -> None:
        self.write_register(r.HR_PIN_BASE + slot, r.EMPTY_PIN if pin is None else pin)

    def get_pin(self, slot: int) -> int | None:
        value = self.read_holding_registers(r.HR_PIN_BASE + slot)[0]
        return None if value == r.EMPTY_PIN else value

    def set_config(self, name: str, value: int) -> None:
        self.write_register(r.CONFIG_REGISTERS[name], value)

    def get_config(self) -> dict[str, int]:
        values = self.read_holding_registers(0, len(r.CONFIG_REGISTERS))
        return dict(zip(r.CONFIG_REGISTERS, values))

    def remote_unlock(self) -> None:
        self.write_coil(r.CO_REMOTE_UNLOCK, True)

    # ---- simulation hooks (only on the simulator) -------------------------
    def press_keys(self, keys: str) -> None:
        for key in keys:
            self.write_register(r.HR_SIM_KEYPAD, ord(key))

    def enter_pin(self, pin: str) -> None:
        """Types the PIN followed by '#'. Pass a string to keep leading zeros."""
        self.press_keys(f"{pin}#")

    def set_door_open(self, open_: bool) -> None:
        self.write_register(r.HR_SIM_DOOR_SENSOR, 1 if open_ else 0)

    # ---- events ------------------------------------------------------------
    def events(self, since: int = 0) -> list[Event]:
        """Events newer than `since` that are still in the device's window, oldest first."""
        count = r.EVENT_WINDOW * r.IR_EVENT_REGS_PER_SLOT
        regs = self.read_input_registers(r.IR_EVENT_BASE, count)
        events = []
        for i in range(0, count, r.IR_EVENT_REGS_PER_SLOT):
            seq, code, data = regs[i : i + 3]
            if seq != 0 and seq > since:
                events.append(Event(seq, r.EventCode(code), data))
        return sorted(events, key=lambda e: e.seq)

    def latest_event(self) -> Event:
        return self.events()[-1]

    def wait_for(self, condition: Callable[[], bool], timeout: float = 5.0, poll: float = 0.05) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(poll)
        raise TimeoutError(f"condition not met within {timeout} s")
