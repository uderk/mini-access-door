"""Protocol-level tests: does the device follow the Modbus rules and its register map?"""

import socket

import pytest

from door_master import DoorError, EventCode, registers


def test_firmware_version(raw_door):
    """Device reports firmware version 1.0"""
    assert raw_door.firmware_version() == registers.FIRMWARE_VERSION


def test_factory_defaults(raw_door):
    """A new device starts with default settings and no PINs"""
    assert raw_door.get_config() == {
        "unlock_time_s": 5,
        "lockout_threshold": 3,
        "lockout_time_s": 30,
        "held_open_time_s": 10,
    }
    assert all(raw_door.get_pin(slot) is None for slot in range(registers.MAX_USERS))


def test_unmapped_register_gives_illegal_address(raw_door):
    """Reading a register that doesn't exist returns 'illegal data address', and the error names that register"""
    with pytest.raises(DoorError) as err:
        raw_door.read_holding_registers(50)
    assert err.value.exception_code == registers.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS
    assert "read holding register 50 failed" in str(err.value)


def test_failed_range_read_names_the_whole_range(raw_door):
    """When reading several registers fails, the error names the whole range, not only the first one"""
    with pytest.raises(DoorError) as err:
        raw_door.read_holding_registers(0, count=11)  # 0..10 crosses the unmapped gap 4..9
    assert err.value.exception_code == registers.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS
    assert "read holding registers 0..10 failed" in str(err.value)


@pytest.mark.parametrize(
    "name, value",
    [("unlock_time_s", 0), ("unlock_time_s", 256), ("lockout_threshold", 11), ("lockout_time_s", 3601)],
    ids=["unlock time 0 s", "unlock time 256 s", "lockout threshold 11", "lockout time 3601 s"],
)
def test_out_of_range_config_gives_illegal_value(raw_door, name, value):
    """Out-of-range setting is rejected and nothing changes"""
    before = raw_door.get_config()
    with pytest.raises(DoorError) as err:
        raw_door.set_config(name, value)
    assert err.value.exception_code == registers.ModbusExceptionCode.ILLEGAL_DATA_VALUE
    assert raw_door.get_config() == before  # nothing changed


def test_invalid_pin_value_rejected(raw_door):
    """A PIN above 9999 is rejected and the PIN slot stays empty"""
    assert raw_door.get_pin(0) is None  # before: empty

    with pytest.raises(DoorError) as err:
        raw_door.set_pin(0, registers.MAX_PIN + 1)

    assert err.value.exception_code == registers.ModbusExceptionCode.ILLEGAL_DATA_VALUE
    assert raw_door.get_pin(0) is None  # nothing was stored


def test_remote_unlock_coil_reads_back_zero(raw_door):
    """Remote unlock button always reads back as off"""
    assert raw_door.state() == registers.State.LOCKED  # before

    raw_door.remote_unlock()

    assert raw_door.state() == registers.State.UNLOCKED  # the press did something...
    assert raw_door.read_coils(registers.COIL_REMOTE_UNLOCK) == [False]  # ...but the button reads off


def test_config_change_is_logged(raw_door):
    """Changing a setting is recorded in the event log"""
    assert raw_door.get_config()["unlock_time_s"] == 5  # before: factory default
    seq = raw_door.status().event_seq

    raw_door.set_config("unlock_time_s", 7)

    assert raw_door.get_config()["unlock_time_s"] == 7
    (event,) = raw_door.events(since=seq)
    assert event.code == registers.EventCode.CONFIG_CHANGED
    assert event.data == registers.HOLDING_REG_UNLOCK_TIME_S


def test_event_window_overflow_is_reported(raw_door):
    """When more than 8 events happen between two polls, the lost ones are counted"""
    seq = raw_door.status().event_seq
    for i in range(12):  # 12 events, but the device keeps only 8
        raw_door.set_config("unlock_time_s", 10 + i)
    events, lost = raw_door.poll_events(since=seq)
    assert len(events) == registers.EVENT_WINDOW
    assert lost == 4
    assert events[0].seq == seq + 5  # the 5th new event is the oldest one left


def test_write_multiple_registers(raw_door):
    """Several PINs can be written in one request"""
    assert [raw_door.get_pin(slot) for slot in range(3)] == [None, None, None]  # before: empty

    raw_door.write_registers(registers.HOLDING_REG_PIN_BASE, [1111, 2222, 3333])

    assert [raw_door.get_pin(slot) for slot in range(3)] == [1111, 2222, 3333]


def test_factory_reset_brings_back_a_new_device(raw_door):
    """A factory reset brings back the settings, PINs and event log of a new device"""
    factory_settings = raw_door.get_config()
    raw_door.set_pin(0, 1234)
    raw_door.set_config("unlock_time_s", 9)
    before = raw_door.status()
    assert raw_door.get_pin(0) == 1234  # before: a used device
    assert raw_door.get_config()["unlock_time_s"] == 9
    assert before.event_seq > 1

    raw_door.factory_reset()

    assert raw_door.get_pin(0) is None
    assert raw_door.get_config() == factory_settings
    assert raw_door.status().event_seq == 1  # a fresh event log: only the power-up
    assert raw_door.latest_event().code == EventCode.POWER_UP


def _send_raw_frame(host: str, port: int, frame: bytes) -> bytes:
    """Sends one frame on its own connection and returns what came back within 0.5 s (maybe nothing)."""
    with socket.create_connection((host, port), timeout=2) as connection:
        connection.sendall(frame)
        connection.settimeout(0.5)
        try:
            return connection.recv(256)
        except TimeoutError:
            return b""


def test_damaged_rtu_frame_is_ignored(raw_door, framing):
    """Over a serial-style link, a damaged message gets no answer and changes nothing"""
    if framing != "rtu":
        pytest.skip("RTU framing only (DOOR_FRAMING=rtu)")
    # PIN slot 0 (holding register 10) = 1234 from unit 1: a normal register, so this works on every
    # RTU target, not only where the test hooks are on. Valid CRC: 2B 55 (pymodbus); damaged: 2B 54.
    valid = bytes.fromhex("01 06 00 0A 04 D2 2B 55")
    damaged = bytes.fromhex("01 06 00 0A 04 D2 2B 54")
    assert raw_door.get_pin(0) is None  # before

    assert _send_raw_frame(raw_door.host, raw_door.port, damaged) == b""  # no answer
    assert raw_door.get_pin(0) is None  # not executed

    assert _send_raw_frame(raw_door.host, raw_door.port, valid) == valid  # answered: the echo
    assert raw_door.get_pin(0) == 1234  # executed
