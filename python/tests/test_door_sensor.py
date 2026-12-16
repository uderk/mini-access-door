"""Door sensor behaviour: forced-open and held-open alarms."""

from door_master import EventCode, State


def codes_since(door, seq):
    return [e.code for e in door.events(since=seq)]


def test_opening_a_locked_door_is_forced_open(door):
    """Opening a locked door raises a forced-open alarm"""
    before = door.status()
    assert before.lock_engaged
    assert not before.door_open

    door.set_door_open(True)

    assert door.status().door_open
    assert codes_since(door, before.event_seq) == [EventCode.DOOR_OPENED, EventCode.DOOR_FORCED_OPEN]


def test_opening_an_unlocked_door_is_normal(door):
    """Opening and closing an unlocked door raises no alarm"""
    door.remote_unlock()
    before = door.status()
    assert before.state == State.UNLOCKED
    assert not before.door_open

    door.set_door_open(True)
    door.set_door_open(False)

    assert codes_since(door, before.event_seq) == [EventCode.DOOR_OPENED, EventCode.DOOR_CLOSED]


def test_door_held_open_alarm(door):
    """Door left open too long raises a held-open alarm"""
    door.remote_unlock()
    door.set_door_open(True)
    assert EventCode.DOOR_HELD_OPEN not in [e.code for e in door.events()]  # before: no alarm yet

    door.wait_for(
        lambda: EventCode.DOOR_HELD_OPEN in [e.code for e in door.events()], timeout=4, what="held-open alarm"
    )


def test_writing_the_same_sensor_value_twice_logs_once(door):
    """Repeated 'door open' reading is logged only once"""
    door.remote_unlock()
    before = door.status()
    assert not before.door_open

    door.set_door_open(True)
    door.set_door_open(True)

    opened = [c for c in codes_since(door, before.event_seq) if c == EventCode.DOOR_OPENED]
    assert len(opened) == 1
