"""How a test gets a fresh device on a target that keeps running between tests (Wokwi).

A plain module, not a test file: conftest.py uses it for the device fixture, and test_fixtures.py
tests it. A conftest is loaded by pytest and shouldn't be imported by tests.
"""

from __future__ import annotations

import pytest

from door_master import DoorError, registers


def reset_running_device(client) -> None:
    """Factory reset through the test hook. A target without the hook gets a clear error."""
    try:
        client.factory_reset()
    except DoorError as error:
        if error.exception_code == registers.ModbusExceptionCode.ILLEGAL_DATA_ADDRESS:
            pytest.fail(
                "this target has no factory-reset test hook (real hardware answers exception 02), "
                "so tests can't get a fresh device; the Stage C reset (a reboot over DTR) is not built yet",
                pytrace=False,
            )
        raise
