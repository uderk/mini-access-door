"""Door sensor behaviour: forced-open and held-open alarms."""

from door_master import EventCode


def codes_since(door, seq):
    return [e.code for e in door.events(since=seq)]


def test_opening_a_locked_door_is_forced_open(door):
    """Opening a locked door raises a forced-open alarm"""
    seq = door.status().event_seq
    door.set_door_open(True)
    assert codes_since(door, seq) == [EventCode.DOOR_OPENED, EventCode.DOOR_FORCED_OPEN]


def test_opening_an_unlocked_door_is_normal(door):
    """Opening and closing an unlocked door raises no alarm"""
    door.remote_unlock()
    seq = door.status().event_seq
    door.set_door_open(True)
    door.set_door_open(False)
    assert codes_since(door, seq) == [EventCode.DOOR_OPENED, EventCode.DOOR_CLOSED]


def test_door_held_open_alarm(door):
    """Door left open too long raises a held-open alarm"""
    door.remote_unlock()
    door.set_door_open(True)
    door.wait_for(lambda: EventCode.DOOR_HELD_OPEN in [e.code for e in door.events()], timeout=4)


def test_writing_the_same_sensor_value_twice_logs_once(door):
    """Repeated 'door open' reading is logged only once"""
    seq = door.status().event_seq
    door.remote_unlock()
    door.set_door_open(True)
    door.set_door_open(True)
    opened = [c for c in codes_since(door, seq) if c == EventCode.DOOR_OPENED]
    assert len(opened) == 1
