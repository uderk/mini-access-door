"""Protocol-level tests: does the device follow the Modbus rules and its register map?"""

import pytest

from door_master import DoorError
from door_master import registers as r


def test_firmware_version(raw_door):
    assert raw_door.firmware_version() == r.FIRMWARE_VERSION


def test_factory_defaults(raw_door):
    assert raw_door.get_config() == {
        "unlock_time_s": 5,
        "lockout_threshold": 3,
        "lockout_time_s": 30,
        "held_open_time_s": 10,
    }
    assert all(raw_door.get_pin(slot) is None for slot in range(r.MAX_USERS))


def test_unmapped_register_gives_illegal_address(raw_door):
    with pytest.raises(DoorError) as err:
        raw_door.read_holding_registers(50)
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS


@pytest.mark.parametrize(
    "name, value",
    [("unlock_time_s", 0), ("unlock_time_s", 256), ("lockout_threshold", 11), ("lockout_time_s", 3601)],
)
def test_out_of_range_config_gives_illegal_value(raw_door, name, value):
    before = raw_door.get_config()
    with pytest.raises(DoorError) as err:
        raw_door.set_config(name, value)
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_VALUE
    assert raw_door.get_config() == before  # nothing changed


def test_invalid_pin_value_rejected(raw_door):
    with pytest.raises(DoorError) as err:
        raw_door.set_pin(0, 10000)
    assert err.value.exception_code == r.ModbusExceptionCode.ILLEGAL_DATA_VALUE


def test_remote_unlock_coil_reads_back_zero(raw_door):
    raw_door.remote_unlock()
    rr = raw_door._client.read_coils(r.CO_REMOTE_UNLOCK, count=1)
    assert not rr.isError()
    assert rr.bits[0] is False


def test_config_change_is_logged(raw_door):
    seq = raw_door.status().event_seq
    raw_door.set_config("unlock_time_s", 7)
    (event,) = raw_door.events(since=seq)
    assert event.code == r.EventCode.CONFIG_CHANGED
    assert event.data == r.HR_UNLOCK_TIME_S


def test_write_multiple_registers(raw_door):
    raw_door.write_registers(r.HR_PIN_BASE, [1111, 2222, 3333])
    assert [raw_door.get_pin(s) for s in range(3)] == [1111, 2222, 3333]
