"""Access control behaviour: PINs, relocking, lockout, remote unlock.

These tests use the `door` fixture: timers are 1 s unlock, 2 s lockout,
2 s held-open, lockout after 3 wrong PINs.

Each test checks the state BEFORE the action too, so it proves the action
caused the change (and not a door that was already in the end state).
"""

import logging
import time

from door_master import EventCode, State, registers

log = logging.getLogger("door")

# Waiting this long gets safely past the keypad timeout (registers.KEYPAD_TIMEOUT_MS).
PAST_KEYPAD_TIMEOUT_S = registers.KEYPAD_TIMEOUT_MS / 1000 + 1


def test_correct_pin_grants_access(door):
    """Correct PIN unlocks the door and records who entered"""
    door.set_pin(3, 1234)
    before = door.status()
    assert before.state == State.LOCKED
    assert before.lock_engaged
    assert not before.led_green

    door.enter_pin("1234")

    after = door.status()
    assert after.state == State.UNLOCKED
    assert not after.lock_engaged
    assert after.led_green
    event = door.latest_event()
    assert event.code == EventCode.ACCESS_GRANTED
    assert event.data == 3  # the user slot


def test_door_relocks_after_unlock_time(door):
    """Door locks again by itself after the unlock time"""
    door.set_pin(0, 1234)
    door.enter_pin("1234")
    assert door.state() == State.UNLOCKED  # before: open

    door.wait_for(lambda: door.state() == State.LOCKED, timeout=3, what="door locks again")

    assert door.latest_event().code == EventCode.RELOCKED


def test_wrong_pin_denied(door):
    """Wrong PIN is denied and counted as a failed attempt"""
    door.set_pin(0, 1234)
    before = door.status()
    assert before.state == State.LOCKED
    assert before.failed_attempts == 0

    door.enter_pin("4321")

    after = door.status()
    assert after.state == State.LOCKED
    assert after.failed_attempts == 1
    assert door.latest_event().code == EventCode.ACCESS_DENIED


def test_wrong_pin_blinks_the_red_led(door):
    """A wrong PIN makes the red LED blink briefly, so the person at the keypad sees it was refused"""
    door.set_pin(0, 1234)
    before = door.status()
    assert before.state == State.LOCKED
    assert not before.led_red

    door.enter_pin("4321")

    # The status must come back within the blink (1 s): easy on the simulator, and Wokwi answers in
    # about 50 ms. On a slower link this check would fail although the firmware is right.
    assert door.status().led_red  # the blink
    blink_s = registers.WRONG_PIN_BLINK_MS / 1000
    door.wait_for(lambda: not door.status().led_red, timeout=blink_s + 2, what="the red LED goes off again")
    assert door.state() == State.LOCKED  # a blink, not a lockout


def test_wrong_pin_while_the_door_is_open_keeps_the_led_green(door):
    """A wrong PIN while the door is open is counted, but the LED stays green: never red and green together"""
    door.set_pin(0, 1234)
    door.enter_pin("1234")
    before = door.status()
    assert before.state == State.UNLOCKED  # before: open
    assert before.led_green
    assert not before.led_red

    door.enter_pin("1111")  # the door fixture keeps the door open 1 s: these checks fit well inside

    after = door.status()
    assert after.state == State.UNLOCKED
    assert after.failed_attempts == 1  # still counted
    assert after.led_green
    assert not after.led_red


def test_pin_must_have_exactly_four_digits(door):
    """PIN must be typed as exactly 4 digits, including leading zeros"""
    door.set_pin(0, 42)  # stored as 42, typed as "0042"
    assert door.state() == State.LOCKED  # before

    door.enter_pin("42")
    assert door.state() == State.LOCKED  # 2 digits: denied

    door.enter_pin("0042")
    assert door.state() == State.UNLOCKED  # 4 digits: accepted


def test_star_clears_the_entry(door):
    """The * key clears a mistyped entry"""
    door.set_pin(0, 1234)
    assert door.state() == State.LOCKED  # before

    door.press_keys("98*1234#")

    assert door.state() == State.UNLOCKED


def test_half_typed_pin_is_forgotten_after_a_pause(door):
    """Digits left on the keypad are forgotten after a pause, so the next person can't finish someone else's PIN"""
    door.set_pin(0, 1234)
    before = door.status()
    assert before.state == State.LOCKED
    assert before.failed_attempts == 0

    door.press_keys("12")  # someone starts typing and walks away
    # The keypad timeout changes nothing visible (no event, no register), so there is nothing to
    # wait_for: the only way is to wait it out (rule 7 exception for a device timer with no visible effect).
    log.info("waiting %g s, longer than the keypad timeout", PAST_KEYPAD_TIMEOUT_S)
    time.sleep(PAST_KEYPAD_TIMEOUT_S)
    door.press_keys("34#")  # the next person types only the second half

    after = door.status()
    assert after.state == State.LOCKED  # "34" alone is too short: denied
    assert after.failed_attempts == 1
    assert door.latest_event().code == EventCode.ACCESS_DENIED


def test_lockout_and_recovery(door):
    """Three wrong PINs block the keypad until the lockout time is over"""
    door.set_pin(0, 1234)
    before = door.status()
    assert before.state == State.LOCKED
    assert before.failed_attempts == 0
    assert not before.led_red

    for wrong in ("1111", "2222", "3333"):
        door.enter_pin(wrong)

    locked_out = door.status()
    assert locked_out.state == State.LOCKED_OUT
    assert locked_out.led_red

    door.enter_pin("1234")  # correct, but locked out
    assert door.state() == State.LOCKED_OUT
    assert door.latest_event().code == EventCode.DENIED_LOCKED_OUT

    door.wait_for(lambda: door.state() == State.LOCKED, timeout=4, what="lockout ends")
    door.enter_pin("1234")
    assert door.state() == State.UNLOCKED


def test_remote_unlock(door):
    """Operator can unlock the door remotely"""
    assert door.state() == State.LOCKED  # before

    door.remote_unlock()

    assert door.state() == State.UNLOCKED
    assert door.latest_event().code == EventCode.REMOTE_UNLOCK


def test_removed_pin_no_longer_works(door):
    """A deleted PIN no longer opens the door"""
    door.set_pin(0, 1234)
    door.set_pin(0, None)
    assert door.get_pin(0) is None  # before: the slot really is empty
    assert door.state() == State.LOCKED

    door.enter_pin("1234")

    assert door.state() == State.LOCKED
    assert door.latest_event().code == EventCode.ACCESS_DENIED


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


def test_all_pin_slots_are_read_at_once(door):
    """All PIN slots can be read at once, empty slots included"""
    assert door.get_pins() == [None] * registers.MAX_USERS  # before: a fresh door has no PINs
    door.set_pin(0, 1234)
    door.set_pin(registers.MAX_USERS - 1, 42)
    pins = door.get_pins()
    assert pins[0] == 1234 and pins[-1] == 42  # after: the first and the last slot
    assert pins[1:-1] == [None] * (registers.MAX_USERS - 2)
