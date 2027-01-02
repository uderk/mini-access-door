"""DoorClient: a Modbus master that speaks the door's language.

Tests and the CLI use this class instead of raw register numbers, so a test
reads like "enter PIN 1234" instead of "write 0x31 to holding register 100".
"""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

import serial
from pymodbus import FramerType
from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ModbusException

from . import registers

# Every action is logged in plain words at INFO ("set PIN slot 0 = 1234"),
# the Modbus requests behind it at DEBUG ("write holding register 10 = 1234 (function code 06)").
log = logging.getLogger("door")


class DoorError(Exception):
    """The device answered with a Modbus exception, or did not answer."""

    def __init__(self, message: str, exception_code: int | None = None):
        super().__init__(message)
        self.exception_code = exception_code


# Event sequence numbers run 1..65535 and then continue at 1 (0 means "empty slot").
# Comparing them with < or > breaks at the wrap, so use these helpers instead.
SEQ_MODULUS = 0xFFFF


def seq_distance(older: int, newer: int) -> int:
    """How many events `newer` comes after `older`, counted across the wrap."""
    return (newer - older) % SEQ_MODULUS


def is_newer(seq: int, reference: int) -> bool:
    """True if `seq` came after `reference` (within half the sequence range)."""
    return 0 < seq_distance(reference, seq) < SEQ_MODULUS // 2


def next_seq(seq: int) -> int:
    return 1 if seq == SEQ_MODULUS else seq + 1


def newest_seq(seqs) -> int:
    """The newest sequence number: the one no other number is newer than.

    The window is not always a run of consecutive numbers: right after the
    65535 -> 1 wrap, slot 0 keeps an older event until seq 8 overwrites it.
    """
    in_window = set(seqs)
    return next(seq for seq in in_window if not any(is_newer(other, seq) for other in in_window))


@dataclass(frozen=True)
class Event:
    seq: int
    code: registers.EventCode
    data: int

    def __str__(self) -> str:
        return f"#{self.seq:<5} {self.short()}"

    def short(self) -> str:
        """Event name plus what its data means, e.g. 'CONFIG_CHANGED PIN slot 3'."""
        detail = self.data_text()
        return f"{self.code.name} {detail}" if detail else self.code.name

    def data_text(self) -> str:
        if self.data == registers.NO_DATA:
            return ""
        if self.code == registers.EventCode.ACCESS_GRANTED:
            return f"user slot {self.data}"
        if self.code == registers.EventCode.CONFIG_CHANGED:
            if self.data >= registers.PIN_SLOT_EVENT_DATA:
                return f"PIN slot {self.data - registers.PIN_SLOT_EVENT_DATA}"
            names = list(registers.CONFIG_REGISTERS)
            if self.data < len(names):
                return names[self.data]
        return f"data={self.data}"


@dataclass(frozen=True)
class Status:
    state: registers.State
    lock_engaged: bool
    door_open: bool
    locked_out: bool
    led_green: bool
    led_red: bool
    failed_attempts: int
    event_seq: int


SERIAL_BAUD_RATE = 9600  # the Mega firmware's serial speed (src/mega/main.cpp)
TCP_TIMEOUT_S = 2.0
# A serial device answers within about 50-125 ms (measured on Wokwi; the longest reply, 53 bytes, takes
# about 55 ms at 9600 baud). A request lost on the way costs one timeout before the retry: 0.5 s keeps
# that short enough for the time-sensitive tests (lockout, relock), with a 4x margin over the replies.
SERIAL_TIMEOUT_S = 0.5
# Lost requests come in clusters on Wokwi: the same request was lost up to 3 times in a row (frame logs
# of full runs). 3 retries (4 tries) cover that; the worst case, 4 x 0.5 s, is no longer than one TCP timeout.
TCP_RETRIES = 1
SERIAL_RETRIES = 3


class _SerialClient(ModbusSerialClient):
    """pymodbus's serial client, able to open rfc2217:// URLs (Wokwi's serial port).

    pymodbus opens every serial port with write_timeout (and exclusive=True). pyserial's rfc2217
    driver doesn't support write_timeout and raises NotImplementedError, so connect() always failed.
    For rfc2217:// URLs this connect() opens the port like pymodbus does, without those two options;
    real ports (COM3, /dev/ttyACM0) keep pymodbus's own connect(). It sets pymodbus's attributes
    (socket, comm_params, inter_byte_timeout), so recheck it after a pymodbus upgrade:
    test_client_framing.py covers it.
    """

    def connect(self) -> bool:
        if not str(self.comm_params.host).startswith("rfc2217://"):
            return super().connect()
        if self.socket:
            return True
        try:
            self.socket = serial.serial_for_url(
                self.comm_params.host,
                timeout=self.comm_params.timeout_connect,
                bytesize=self.comm_params.bytesize,
                stopbits=self.comm_params.stopbits,
                baudrate=self.comm_params.baudrate,
                parity=self.comm_params.parity,
            )
            self.socket.inter_byte_timeout = self.inter_byte_timeout
        except Exception as error:  # noqa: BLE001  like pymodbus: pyserial raises undocumented exceptions
            log.error("cannot open %s: %s", self.comm_params.host, error)
            self.close()
        return self.socket is not None


class DoorClient:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 5020,
        timeout: float | None = None,
        framing: str = "tcp",
        serial_url: str | None = None,
    ):
        """framing: "tcp" (Modbus TCP, MBAP header) or "rtu" (Modbus RTU frames over the same TCP
        connection: address + PDU + CRC, as on the serial line of Wokwi and the Mega).

        serial_url: talk Modbus RTU over a serial port instead of TCP: a port name like "COM3", or a
        pyserial URL like "rfc2217://localhost:4000" (Wokwi's serial port). host, port and framing are
        then ignored; the framing is always RTU.

        timeout: seconds to wait for a reply. Default: TCP_TIMEOUT_S over TCP, SERIAL_TIMEOUT_S over a
        serial port."""
        if timeout is None:
            timeout = SERIAL_TIMEOUT_S if serial_url else TCP_TIMEOUT_S
        framers = {"tcp": FramerType.SOCKET, "rtu": FramerType.RTU}
        if framing not in framers:
            raise ValueError(f"framing must be 'tcp' or 'rtu', not {framing!r}")
        if serial_url:
            self._client = _SerialClient(
                serial_url,
                framer=FramerType.RTU,
                baudrate=SERIAL_BAUD_RATE,
                timeout=timeout,
                retries=SERIAL_RETRIES,
                trace_packet=self._trace_packet,
            )
            host, port, framing = serial_url, None, "rtu"
        else:
            self._client = ModbusTcpClient(
                host,
                port=port,
                timeout=timeout,
                retries=TCP_RETRIES,
                framer=framers[framing],
                trace_packet=self._trace_packet,
            )
        self._damage_frames = False  # see try_damaged_write()
        self.host, self.port, self.framing = host, port, framing  # where the device is, and how it talks
        self.timeout = timeout  # seconds to wait for a reply
        self._depth = 0  # > 0 while inside another logged action: log details at DEBUG only

    # ---- logging -------------------------------------------------------------
    def _log(self, message: str, *args) -> None:
        log.log(logging.INFO if self._depth == 0 else logging.DEBUG, message, *args)

    @contextmanager
    def _quiet(self):
        """Calls made inside are part of one logged action, so they log at DEBUG."""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    # ---- connection --------------------------------------------------------
    def connect(self) -> bool:
        return self._client.connect()

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> DoorClient:
        if not self.connect():
            raise DoorError("cannot connect to the door")
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- low level ---------------------------------------------------------
    def _check(self, result, what: str):
        if result.isError():
            code = getattr(result, "exception_code", None)
            try:
                reason = f"{code:02d} {registers.ModbusExceptionCode(code).name.lower().replace('_', ' ')}"
            except (TypeError, ValueError):
                reason = str(result)
            log.info("device refused %s: exception %s", what, reason)  # always visible
            raise DoorError(f"{what} failed: {result}", code)
        return result

    @staticmethod
    def _describe(action: str, kind: str, address: int, count: int) -> str:
        """'read input register 5' for one address, 'read input registers 10..33' for a range."""
        if count == 1:
            return f"{action} {kind} {address}"
        return f"{action} {kind}s {address}..{address + count - 1}"

    def read_input_registers(self, address: int, count: int = 1) -> list[int]:
        what = self._describe("read", "input register", address, count)
        values = self._check(self._client.read_input_registers(address, count=count), what).registers
        self._log("%s -> %s (function code 04)", what, values)
        return values

    def read_holding_registers(self, address: int, count: int = 1) -> list[int]:
        what = self._describe("read", "holding register", address, count)
        values = self._check(self._client.read_holding_registers(address, count=count), what).registers
        self._log("%s -> %s (function code 03)", what, values)
        return values

    def write_register(self, address: int, value: int) -> None:
        self._check(self._client.write_register(address, value), f"write holding register {address} = {value}")
        self._log("write holding register %d = %d (function code 06)", address, value)

    def write_registers(self, address: int, values: list[int]) -> None:
        what = f"{self._describe('write', 'holding register', address, len(values))} = {values}"
        self._check(self._client.write_registers(address, values), what)
        self._log("%s (function code 16)", what)

    def read_discrete_inputs(self, address: int, count: int = 1) -> list[bool]:
        what = self._describe("read", "discrete input", address, count)
        bits = self._check(self._client.read_discrete_inputs(address, count=count), what).bits[:count]
        self._log("%s -> %s (function code 02)", what, [int(b) for b in bits])
        return bits

    def read_coils(self, address: int, count: int = 1) -> list[bool]:
        what = self._describe("read", "coil", address, count)
        bits = self._check(self._client.read_coils(address, count=count), what).bits[:count]
        self._log("%s -> %s (function code 01)", what, [int(b) for b in bits])
        return bits

    def write_coil(self, address: int, value: bool) -> None:
        self._check(self._client.write_coil(address, value), f"write coil {address} = {int(value)}")
        self._log("write coil %d = %d (function code 05)", address, int(value))

    # ---- device level ------------------------------------------------------
    def firmware_version(self) -> int:
        with self._quiet():
            version = self.read_input_registers(registers.INPUT_REG_FW_VERSION)[0]
        self._log("firmware version is %d.%d", version >> 8, version & 0xFF)
        return version

    def status(self) -> Status:
        with self._quiet():
            input_regs = self.read_input_registers(registers.INPUT_REG_STATE, 3)  # state, failed attempts, event seq
            discrete_inputs = self.read_discrete_inputs(0, registers.DISCRETE_INPUT_COUNT)
        status = Status(
            state=registers.State(input_regs[0]),
            failed_attempts=input_regs[1],
            event_seq=input_regs[2],
            lock_engaged=discrete_inputs[registers.DISCRETE_INPUT_LOCK_ENGAGED],
            door_open=discrete_inputs[registers.DISCRETE_INPUT_DOOR_OPEN],
            locked_out=discrete_inputs[registers.DISCRETE_INPUT_LOCKED_OUT],
            led_green=discrete_inputs[registers.DISCRETE_INPUT_LED_GREEN],
            led_red=discrete_inputs[registers.DISCRETE_INPUT_LED_RED],
        )
        self._log(
            "status snapshot: state=%s | lock=%s | door=%s | green LED=%s | red LED=%s"
            " | failed attempts=%d | last event=#%d",
            status.state.name,
            "engaged" if status.lock_engaged else "released",
            "open" if status.door_open else "closed",
            "on" if status.led_green else "off",
            "on" if status.led_red else "off",
            status.failed_attempts,
            status.event_seq,
        )
        return status

    def state(self) -> registers.State:
        with self._quiet():
            state = registers.State(self.read_input_registers(registers.INPUT_REG_STATE)[0])
        self._log("state is %s", state.name)
        return state

    def set_pin(self, slot: int, pin: int | None) -> None:
        self._log("set PIN slot %d = %s", slot, "empty" if pin is None else pin)
        with self._quiet():
            self.write_register(registers.HOLDING_REG_PIN_BASE + slot, registers.EMPTY_PIN if pin is None else pin)

    def get_pin(self, slot: int) -> int | None:
        with self._quiet():
            value = self.read_holding_registers(registers.HOLDING_REG_PIN_BASE + slot)[0]
        pin = None if value == registers.EMPTY_PIN else value
        self._log("PIN slot %d is %s", slot, "empty" if pin is None else pin)
        return pin

    def get_pins(self) -> list[int | None]:
        """All PIN slots in one request, slot 0 first; None is an empty slot."""
        with self._quiet():
            values = self.read_holding_registers(registers.HOLDING_REG_PIN_BASE, registers.MAX_USERS)
        pins = [None if value == registers.EMPTY_PIN else value for value in values]
        self._log(
            "PIN slots: %s", ", ".join(f"{slot}={'empty' if pin is None else pin}" for slot, pin in enumerate(pins))
        )
        return pins

    def clear_pins(self) -> None:
        """Empties every PIN slot in one request."""
        self._log("clear all %d PIN slots", registers.MAX_USERS)
        with self._quiet():
            self.write_registers(registers.HOLDING_REG_PIN_BASE, [registers.EMPTY_PIN] * registers.MAX_USERS)

    def set_config(self, name: str, value: int) -> None:
        self._log("set %s = %d", name, value)
        with self._quiet():
            self.write_register(registers.CONFIG_REGISTERS[name], value)

    def get_config(self) -> dict[str, int]:
        with self._quiet():
            values = self.read_holding_registers(0, len(registers.CONFIG_REGISTERS))
        config = dict(zip(registers.CONFIG_REGISTERS, values, strict=True))
        self._log("config is %s", ", ".join(f"{k}={v}" for k, v in config.items()))
        return config

    def remote_unlock(self) -> None:
        self._log("remote unlock")
        with self._quiet():
            self.write_coil(registers.COIL_REMOTE_UNLOCK, True)

    # ---- simulation hooks (only on the simulator) -------------------------
    def press_keys(self, keys: str) -> None:
        self._log("keypad: %s", keys)
        with self._quiet():
            for key in keys:
                self.write_register(registers.HOLDING_REG_SIM_KEYPAD, ord(key))

    def enter_pin(self, pin: str) -> None:
        """Types the PIN followed by '#'. Pass a string to keep leading zeros."""
        self.press_keys(f"{pin}#")

    def set_door_open(self, open_: bool) -> None:
        self._log("door sensor: %s", "open" if open_ else "closed")
        with self._quiet():
            self.write_register(registers.HOLDING_REG_SIM_DOOR_SENSOR, 1 if open_ else 0)

    def _trace_packet(self, sending: bool, data: bytes) -> bytes:
        """pymodbus calls this with every frame it sends or receives, and sends what it returns."""
        if sending and self._damage_frames:
            return data[:-1] + bytes([data[-1] ^ 0x01])  # flip one bit of the last byte: the CRC in RTU
        return data

    @property
    def retries(self) -> int:
        """Extra tries after a lost reply, as pymodbus actually uses them."""
        return self._client.retries

    def send_request_in_pieces(self, pieces: list[bytes], pause_s: float) -> bytes:
        """Sends one raw request in pieces, with a pause between them, on a new TCP connection, and
        returns the reply (b"" if none within a second). For protocol tests of the device's framing:
        a pause inside a request, or a request that stops half-way. TCP targets only (the simulator):
        it needs a second connection and exact control over when each byte leaves."""
        if self.port is None:
            raise ValueError("send_request_in_pieces needs a TCP target (the simulator), not a serial port")
        self._log("send %s in %d pieces, %.1f s apart", b"".join(pieces).hex(" "), len(pieces), pause_s)
        with socket.create_connection((self.host, self.port), timeout=2) as connection:
            for i, piece in enumerate(pieces):
                if i:
                    time.sleep(pause_s)  # not waiting for the device: the pause is the stimulus
                connection.sendall(piece)
            connection.settimeout(1.0)
            try:
                reply = connection.recv(256)
            except TimeoutError:
                reply = b""
        self._log("reply: %s", reply.hex(" ") if reply else "none")
        return reply

    def try_damaged_write(self, address: int, value: int) -> bool:
        """Writes a holding register, but damages the last byte of every frame on the way (the CRC
        in RTU, so the frame no longer matches it), retries included. Returns True if the device
        answered. A device must ignore a damaged frame, so this should return False after the timeout.
        Uses the normal connection and pymodbus's documented trace_packet hook, so it works on any
        target, also one that takes only one client (a serial bridge, Wokwi's serial port)."""
        self._log("write holding register %d = %d with a damaged frame", address, value)
        self._damage_frames = True
        try:
            with self._quiet():
                self.write_register(address, value)
            return True
        except (DoorError, ModbusException):
            return False
        finally:
            self._damage_frames = False

    def factory_reset(self) -> None:
        """Puts the device back into its factory state (test hook): no PINs, default settings,
        a fresh event log (the uptime keeps counting). For targets that keep running between tests, like Wokwi."""
        self._log("factory reset (test hook)")
        with self._quiet():
            self.write_register(registers.HOLDING_REG_SIM_FACTORY_RESET, 1)

    # ---- events ------------------------------------------------------------
    def events(self, since: int = 0) -> list[Event]:
        """Events newer than `since` that are still in the device's window, oldest first.

        `since=0` means all events in the window. Works across the 65535 -> 1 wrap.
        """
        return self.poll_events(since)[0]

    def poll_events(self, since: int = 0) -> tuple[list[Event], int]:
        """Like events(), plus how many events after `since` are already gone."""
        with self._quiet():
            events, lost = self._read_events(since)
        listed = ", ".join(f"#{e.seq} {e.short()}" for e in events) or "none"
        self._log("events after #%d: %s%s", since, listed, f" ({lost} lost)" if lost else "")
        return events, lost

    def _read_events(self, since: int) -> tuple[list[Event], int]:
        """Reads the event window; see poll_events.

        The device keeps only the last 8 events. If more than 8 happened since
        the last poll, the oldest ones were overwritten; the second value says
        how many, so the caller can report the gap instead of missing it.
        """
        count = registers.EVENT_WINDOW * registers.INPUT_REG_EVENT_REGS_PER_SLOT
        regs = self.read_input_registers(registers.INPUT_REG_EVENT_BASE, count)
        window = [
            Event(regs[i], registers.EventCode(regs[i + 1]), regs[i + 2])
            for i in range(0, count, registers.INPUT_REG_EVENT_REGS_PER_SLOT)
            if regs[i] != 0
        ]
        if not window:
            return [], 0
        newest = newest_seq(e.seq for e in window)
        window.sort(key=lambda e: seq_distance(e.seq, newest), reverse=True)  # oldest first
        if since == 0:
            return window, 0
        new = [e for e in window if is_newer(e.seq, since)]
        if not new:
            return [], 0
        lost = seq_distance(since, newest) - len(new)  # happened after `since` but not in the window
        return new, lost

    def latest_event(self) -> Event:
        with self._quiet():
            event = self.events()[-1]
        self._log("latest event: #%d %s", event.seq, event.short())
        return event

    def wait_for(
        self, condition: Callable[[], bool], timeout: float = 5.0, poll: float = 0.05, what: str = "condition"
    ) -> None:
        """Polls `condition` until it returns True; `what` describes it in the log."""
        self._log("waiting up to %.1f s for: %s", timeout, what)
        start = time.monotonic()
        met = False
        with self._quiet():  # the repeated polls go to DEBUG
            while time.monotonic() - start < timeout:
                if condition():
                    met = True
                    break
                time.sleep(poll)
        elapsed = time.monotonic() - start
        if not met:
            self._log("gave up after %.2f s: %s", elapsed, what)
            raise TimeoutError(f"{what}: not met within {timeout} s")
        self._log("done after %.2f s: %s", elapsed, what)
