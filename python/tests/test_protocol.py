"""Protocol-level tests: does the device follow the Modbus rules and its register map?"""

import pytest

from door_master import DoorError
from door_master import registers as r


def test_firmware_version(raw_door):
    """Device reports firmware version 1.0"""
    assert raw_door.firmware_version() == r.FIRMWARE_VERSION


def test_factory_defaults(raw_door):
    """A new device starts with default settings and no PINs"""
    assert raw_door.get_config() == {
        "unlock_time_s": 5,
        "lockout_threshold": 3,
        "lockout_time_s": 30,
        "held_open_time_s": 10,
    }
    assert all(raw_door.get_pin(slot) is None for slot in range(r.MAX_USERS))


def test_unmapped_register_gives_illegal_address(raw_door):
    """Reading a register that doesn't exist returns 'illegal data address'"""
    with pytest.raises(DoorError) as err:
        raw_door.read_holding_registers(50)
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS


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
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_VALUE
    assert raw_door.get_config() == before  # nothing changed


def test_invalid_pin_value_rejected(raw_door):
    """A PIN above 9999 is rejected"""
    with pytest.raises(DoorError) as err:
        raw_door.set_pin(0, 10000)
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_VALUE


def test_remote_unlock_coil_reads_back_zero(raw_door):
    """Remote unlock button always reads back as off"""
    assert raw_door.state() == r.State.LOCKED  # before

    raw_door.remote_unlock()

    assert raw_door.state() == r.State.UNLOCKED  # the press did something...
    assert raw_door.read_coils(r.COIL_REMOTE_UNLOCK) == [False]  # ...but the button reads off


def test_config_change_is_logged(raw_door):
    """Changing a setting is recorded in the event log"""
    assert raw_door.get_config()["unlock_time_s"] == 5  # before: factory default
    seq = raw_door.status().event_seq

    raw_door.set_config("unlock_time_s", 7)

    assert raw_door.get_config()["unlock_time_s"] == 7
    (event,) = raw_door.events(since=seq)
    assert event.code == r.EventCode.CONFIG_CHANGED
    assert event.data == r.HOLDING_REG_UNLOCK_TIME_S


def test_event_window_overflow_is_reported(raw_door):
    """When more than 8 events happen between two polls, the lost ones are counted"""
    seq = raw_door.status().event_seq
    for i in range(12):  # 12 events, but the device keeps only 8
        raw_door.set_config("unlock_time_s", 10 + i)
    events, lost = raw_door.poll_events(since=seq)
    assert len(events) == r.EVENT_WINDOW
    assert lost == 4
    assert events[0].seq == seq + 5  # the 5th new event is the oldest one left


def test_write_multiple_registers(raw_door):
    """Several PINs can be written in one request"""
    assert [raw_door.get_pin(s) for s in range(3)] == [None, None, None]  # before: empty

    raw_door.write_registers(r.HOLDING_REG_PIN_BASE, [1111, 2222, 3333])

    assert [raw_door.get_pin(s) for s in range(3)] == [1111, 2222, 3333]
