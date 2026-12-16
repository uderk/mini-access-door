"""Access control behaviour: PINs, relocking, lockout, remote unlock.

These tests use the `door` fixture: timers are 1 s unlock, 2 s lockout,
2 s held-open, lockout after 3 wrong PINs.
"""

from door_master import EventCode, State


def test_correct_pin_grants_access(door):
    """Correct PIN unlocks the door and records who entered"""
    door.set_pin(3, 1234)
    door.enter_pin("1234")
    s = door.status()
    assert s.state == State.UNLOCKED
    assert not s.lock_engaged
    assert s.led_green
    event = door.latest_event()
    assert event.code == EventCode.ACCESS_GRANTED
    assert event.data == 3  # the user slot


def test_door_relocks_after_unlock_time(door):
    """Door locks again by itself after the unlock time"""
    door.set_pin(0, 1234)
    door.enter_pin("1234")
    door.wait_for(lambda: door.state() == State.LOCKED, timeout=3)
    assert door.latest_event().code == EventCode.RELOCKED


def test_wrong_pin_denied(door):
    """Wrong PIN is denied and counted as a failed attempt"""
    door.set_pin(0, 1234)
    door.enter_pin("4321")
    assert door.state() == State.LOCKED
    assert door.latest_event().code == EventCode.ACCESS_DENIED
    assert door.status().failed_attempts == 1


def test_pin_must_have_exactly_four_digits(door):
    """PIN must be typed as exactly 4 digits, including leading zeros"""
    door.set_pin(0, 42)  # stored as 42, typed as "0042"
    door.enter_pin("42")
    assert door.state() == State.LOCKED
    door.enter_pin("0042")
    assert door.state() == State.UNLOCKED


def test_star_clears_the_entry(door):
    """The * key clears a mistyped entry"""
    door.set_pin(0, 1234)
    door.press_keys("98*1234#")
    assert door.state() == State.UNLOCKED


def test_lockout_and_recovery(door):
    """Three wrong PINs block the keypad until the lockout time is over"""
    door.set_pin(0, 1234)
    for wrong in ("1111", "2222", "3333"):
        door.enter_pin(wrong)
    s = door.status()
    assert s.state == State.LOCKED_OUT
    assert s.led_red

    door.enter_pin("1234")  # correct, but locked out
    assert door.state() == State.LOCKED_OUT
    assert door.latest_event().code == EventCode.DENIED_LOCKED_OUT

    door.wait_for(lambda: door.state() == State.LOCKED, timeout=4)
    door.enter_pin("1234")
    assert door.state() == State.UNLOCKED


def test_remote_unlock(door):
    """Operator can unlock the door remotely"""
    door.remote_unlock()
    assert door.state() == State.UNLOCKED
    assert door.latest_event().code == EventCode.REMOTE_UNLOCK


def test_removed_pin_no_longer_works(door):
    """A deleted PIN no longer opens the door"""
    door.set_pin(0, 1234)
    door.set_pin(0, None)
    door.enter_pin("1234")
    assert door.state() == State.LOCKED


def test_event_sequence_has_no_gaps(door):
    """Event numbers never skip, whatever happens

    Implicit oracle: whatever happens, sequence numbers increase by exactly 1.
    """
    door.set_pin(0, 1234)
    door.enter_pin("1234")
    door.enter_pin("9999")
    door.set_door_open(True)
    door.set_door_open(False)
    seqs = [e.seq for e in door.events()]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))
