"""The test fixtures themselves: how a test gets a fresh device on a target that keeps running.

No device is needed: a fake client stands in for the device (rule 12).
"""

from __future__ import annotations

import pytest
from fresh_device import reset_running_device

from door_master import DoorError, registers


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
