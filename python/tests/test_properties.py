"""Property-based and metamorphic tests (Lesson 1.1: test oracles).

Instead of hand-picking a few PINs, Hypothesis generates many combinations.
We don't hard-code expected results; we check relations that must ALWAYS hold.

All examples share one simulator (module scope), so each example first
resets the device to a known state.
"""

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from door_master import EventCode, State
from door_master import registers as r

pins = st.integers(min_value=0, max_value=9999)
slots = st.integers(min_value=0, max_value=r.MAX_USERS - 1)

SETTINGS = settings(
    max_examples=25,
    deadline=None,  # network round-trips vary in time
)


def reset(door):
    """Clear all PINs and any lockout, so examples don't influence each other.

    Known limitation: remote unlock is the only fast way to clear the failure
    counter, so every example runs with the door UNLOCKED, never LOCKED.
    PIN checking doesn't depend on that today; test_access.py covers LOCKED.
    """
    door.write_registers(r.HR_PIN_BASE, [r.EMPTY_PIN] * r.MAX_USERS)
    door.remote_unlock()  # also resets the failed-attempt counter
    assert door.state() == State.UNLOCKED  # make the assumption visible


def try_pin(door, pin: int):
    """Types the PIN and returns the resulting event as (code, data)."""
    door.enter_pin(f"{pin:04d}")
    e = door.latest_event()
    return e.code, e.data


@SETTINGS
@given(pin=pins, slot=slots)
def test_revoke_then_regrant_equals_never_revoked(shared_door, pin, slot):
    """Deleting and re-adding a PIN works as if it was never deleted

    Metamorphic relation: set -> revoke -> set gives the same result as just set.
    """
    reset(shared_door)
    shared_door.set_pin(slot, pin)
    direct = try_pin(shared_door, pin)

    reset(shared_door)
    shared_door.set_pin(slot, pin)
    shared_door.set_pin(slot, None)
    shared_door.set_pin(slot, pin)
    via_revoke = try_pin(shared_door, pin)

    assert direct == via_revoke == (EventCode.ACCESS_GRANTED, slot)


@SETTINGS
@given(
    enrolled=st.dictionaries(slots, pins, min_size=1, max_size=4),
    new_slot=slots,
    new_pin=pins,
)
def test_adding_a_user_never_removes_access(shared_door, enrolled, new_slot, new_pin):
    """Adding a new user never locks out existing users

    Metamorphic relation: enrolling another user must not lock anyone out.
    """
    assume(new_slot not in enrolled)  # we want to ADD a user, not replace one
    reset(shared_door)
    for slot, pin in enrolled.items():
        shared_door.set_pin(slot, pin)
    shared_door.set_pin(new_slot, new_pin)

    for slot, pin in enrolled.items():
        code, _ = try_pin(shared_door, pin)
        assert code == EventCode.ACCESS_GRANTED, f"user {slot} lost access"


@SETTINGS
@given(enrolled=st.dictionaries(slots, pins, max_size=4), attempt=pins)
def test_unknown_pin_is_always_denied(shared_door, enrolled, attempt):
    """Any PIN that isn't enrolled is denied"""
    assume(attempt not in enrolled.values())
    reset(shared_door)
    for slot, pin in enrolled.items():
        shared_door.set_pin(slot, pin)
    code, _ = try_pin(shared_door, attempt)
    assert code == EventCode.ACCESS_DENIED
