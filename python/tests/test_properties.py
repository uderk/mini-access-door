"""Property-based and metamorphic tests (Lesson 1.1: test oracles).

Instead of hand-picking a few PINs, Hypothesis generates many combinations.
We don't hard-code expected results; we check relations that must ALWAYS hold.

All examples share one simulator (module scope), so each example first
calls reset_shared_door() from conftest.py; its docstring says what it doesn't reset.
"""

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from door_master import EventCode, State, registers

pins = st.integers(min_value=0, max_value=registers.MAX_PIN)
slots = st.integers(min_value=0, max_value=registers.MAX_USERS - 1)

SETTINGS = settings(
    max_examples=25,
    deadline=None,  # network round-trips vary in time
)


# The events that report the keypad's decision on a PIN.
ACCESS_DECISIONS = {EventCode.ACCESS_GRANTED, EventCode.ACCESS_DENIED, EventCode.DENIED_LOCKED_OUT}


def try_pin(door, pin: int):
    """Types the PIN and returns the access decision it caused, as (code, data).

    The decision is looked up among the events since the keypress, not taken from the newest
    event: other events can follow it before we read. reset_shared_door() leaves the door
    UNLOCKED with FAST_CONFIG's 1 s unlock time, so a RELOCKED often comes right after the
    decision when one request is retried (0.5 s on Wokwi).
    """
    before = door.latest_event().seq
    door.enter_pin(f"{pin:04d}")
    return access_decision(door, since=before)


def access_decision(door, since: int):
    """The first access decision after event `since`, as (code, data)."""
    events = door.events(since=since)
    for event in events:
        if event.code in ACCESS_DECISIONS:
            return event.code, event.data
    listed = ", ".join(str(event) for event in events) or "none"
    raise AssertionError(f"no access decision after event #{since}; events: {listed}")


def test_access_decision_found_after_a_relock(door):
    """The access decision is still found after the door has locked again

    try_pin looks up the decision (ACCESS_DENIED here) among the events since the keypress. The
    old try_pin read only the newest event: on Wokwi, one retried request let the unlock time run
    out between the keypress and the read, so it saw RELOCKED instead. Here the relock happens on
    purpose, so the check doesn't depend on luck. The unlock time is 3 s, not FAST_CONFIG's 1 s,
    so the keypress is surely inside it even when a few requests are retried.
    """
    door.set_config("unlock_time_s", 3)
    door.remote_unlock()  # no PINs enrolled: any PIN is wrong
    assert door.state() == State.UNLOCKED  # before: the keypress must come while the door is unlocked
    before = door.latest_event().seq
    door.enter_pin("0000")
    door.wait_for(lambda: door.state() == State.LOCKED, timeout=5.0, what="door locks again")
    codes = [event.code for event in door.events(since=before)]
    assert codes == [EventCode.ACCESS_DENIED, EventCode.RELOCKED]  # the decision, then the relock
    code, _ = access_decision(door, since=before)
    assert code == EventCode.ACCESS_DENIED


@SETTINGS
@given(pin=pins, slot=slots)
def test_revoke_then_regrant_equals_never_revoked(shared_door, reset_shared_door, pin, slot):
    """Deleting and re-adding a PIN works as if it was never deleted

    Metamorphic relation: set -> revoke -> set gives the same result as just set.
    """
    reset_shared_door()
    shared_door.set_pin(slot, pin)
    direct = try_pin(shared_door, pin)

    reset_shared_door()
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
def test_adding_a_user_never_removes_access(shared_door, reset_shared_door, enrolled, new_slot, new_pin):
    """Adding a new user never locks out existing users

    Metamorphic relation: enrolling another user must not lock anyone out.
    """
    assume(new_slot not in enrolled)  # we want to ADD a user, not replace one
    reset_shared_door()
    for slot, pin in enrolled.items():
        shared_door.set_pin(slot, pin)
    shared_door.set_pin(new_slot, new_pin)

    for slot, pin in enrolled.items():
        code, _ = try_pin(shared_door, pin)
        assert code == EventCode.ACCESS_GRANTED, f"user {slot} lost access"


@SETTINGS
@given(enrolled=st.dictionaries(slots, pins, max_size=4), attempt=pins)
def test_unknown_pin_is_always_denied(shared_door, reset_shared_door, enrolled, attempt):
    """Any PIN that isn't enrolled is denied"""
    assume(attempt not in enrolled.values())
    reset_shared_door()
    for slot, pin in enrolled.items():
        shared_door.set_pin(slot, pin)
    code, _ = try_pin(shared_door, attempt)
    assert code == EventCode.ACCESS_DENIED
