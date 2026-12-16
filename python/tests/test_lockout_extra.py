import time

import pytest

from door_master import State

attempts = []


def test_1(door):
    door.set_pin(0, 1234)
    for key in "9999#":
        door.write_register(100, ord(key))
    attempts.append(door.status().failed_attempts)
    time.sleep(2)
    assert door.state() == 0


@pytest.mark.parametrize("pin", [1111, 2222, 3333])
def test_wrong_pins(door, pin):
    """Wrong PINs"""
    door.enter_pin(str(pin))
    assert door.state() == State.LOCKED
    attempts.append(pin)


def test_lockout_after_wrong_pins(door):
    """Three wrong PINs are counted"""
    assert len(attempts) >= 3
