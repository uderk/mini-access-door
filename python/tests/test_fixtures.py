"""The test fixtures themselves: how a test gets a fresh device on a target that keeps running.

No device is needed: a fake client stands in for the device (rule 12).
"""

from __future__ import annotations

import pytest
from fresh_device import reset_running_device

from door_master import DoorError, registers
from door_master.targets import is_serial_target


class _FakeClient:
    """Answers factory_reset() like a device: fine, or with the given Modbus exception."""

    def __init__(self, exception_code: int | None = None):
        self.exception_code = exception_code
        self.resets = 0

    def factory_reset(self) -> None:
        self.resets += 1
        if self.exception_code is not None:
            raise DoorError("write holding register 102 failed", self.exception_code)


def test_a_running_device_with_the_hook_is_reset():
    """A running device with the reset hook is put back into its factory state"""
    client = _FakeClient()

    reset_running_device(client)

    assert client.resets == 1


def test_a_device_without_the_reset_hook_gives_a_clear_error():
    """A device without the reset hook stops the test with a message that says why"""
    client = _FakeClient(registers.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS)

    with pytest.raises(pytest.fail.Exception) as failure:
        reset_running_device(client)

    assert "no factory-reset test hook" in str(failure.value)


def test_other_device_errors_are_not_hidden():
    """Any other device error during the reset is reported as it is"""
    client = _FakeClient(registers.ModbusExceptionCode.ILLEGAL_DATA_VALUE)

    with pytest.raises(DoorError):
        reset_running_device(client)


@pytest.mark.parametrize(
    "target, serial",
    [
        ("rfc2217://localhost:4000", True),
        ("COM3", True),
        ("com12", True),
        ("/dev/ttyACM0", True),
        ("127.0.0.1:5020", False),
        ("compute01:502", False),
        ("COM3.example.org:502", False),
    ],
    ids=[
        "Wokwi serial URL",
        "Windows port",
        "Windows port in lower case",
        "Linux serial device",
        "host and port",
        "host name starting with com",
        "host name starting with COM3",
    ],
)
def test_serial_targets_are_told_apart_from_host_and_port(target, serial):
    """A serial port is recognised as one, and a host name that only starts with "com" is not"""
    assert is_serial_target(target) is serial
