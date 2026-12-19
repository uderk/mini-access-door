"""Unit tests for the client's event handling, without a device.

Reaching the 65535 -> 1 sequence wrap on a real device takes 65535 events,
so these tests feed DoorClient a fake event window instead.
"""

import pytest

from door_master import DoorClient, EventCode, registers


class FakeWindowClient(DoorClient):
    """A DoorClient whose event registers come from a simulated event history.

    Events are stored exactly like the device does it: event n goes into
    slot n % 8 and overwrites what was there.
    """

    def __init__(self, history):
        super().__init__()  # creates the pymodbus client, but never connects
        self.regs = [0] * (registers.EVENT_WINDOW * registers.INPUT_REG_EVENT_REGS_PER_SLOT)
        for seq in history:
            slot = seq % registers.EVENT_WINDOW
            self.regs[slot * 3 : slot * 3 + 3] = [seq, EventCode.CONFIG_CHANGED, 0]

    def read_input_registers(self, address, count=1):
        assert address == registers.INPUT_REG_EVENT_BASE
        return self.regs[:count]


# 65520 .. 65535, then the counter wraps to 1 (0 is skipped) and goes on to 4.
HISTORY = list(range(65520, 65536)) + [1, 2, 3, 4]
# Resulting window: slot 0 still holds 65528, because no new event has landed
# there since the wrap (the next one will be 8).
WINDOW = [65528, 65533, 65534, 65535, 1, 2, 3, 4]


def test_events_are_ordered_across_the_wrap():
    """Events stay in the right order when the sequence number wraps from 65535 to 1"""
    client = FakeWindowClient(HISTORY)
    assert [e.seq for e in client.events()] == WINDOW


def test_events_since_a_number_before_the_wrap():
    """Asking for events after 65534 also returns the ones after the wrap"""
    client = FakeWindowClient(HISTORY)
    assert [e.seq for e in client.events(since=65534)] == [65535, 1, 2, 3, 4]


def test_latest_event_after_the_wrap():
    """The latest event is found correctly after the wrap"""
    client = FakeWindowClient(HISTORY)
    assert client.latest_event().seq == 4


@pytest.mark.parametrize(
    "since, expected_lost",
    [(65532, 0), (65531, 1), (65527, 4), (65520, 11), (0, 0)],
    ids=["nothing lost", "one lost", "gap inside the window", "eleven lost", "first poll"],
)
def test_lost_events_are_counted_across_the_wrap(since, expected_lost):
    """Lost events are counted correctly, also across the wrap"""
    client = FakeWindowClient(HISTORY)
    _, lost = client.poll_events(since=since)
    assert lost == expected_lost


def test_no_new_events():
    """Polling when nothing happened returns no events and nothing lost"""
    client = FakeWindowClient(HISTORY)
    assert client.poll_events(since=4) == ([], 0)
