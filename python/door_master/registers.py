"""Register map of the mini access door.

Mirrors firmware/lib/door_core/RegisterMap.h and DoorController.h.
If you change one side, change the other (and docs/register-map.md).
"""

from enum import IntEnum

FIRMWARE_VERSION = 0x0100

# Discrete inputs (FC02)
DI_LOCK_ENGAGED = 0
DI_DOOR_OPEN = 1
DI_LOCKED_OUT = 2
DI_LED_GREEN = 3
DI_LED_RED = 4
DI_COUNT = 5

# Coils (FC01 / FC05)
CO_REMOTE_UNLOCK = 0

# Input registers (FC04)
IR_FW_VERSION = 0
IR_STATE = 1
IR_FAILED_ATTEMPTS = 2
IR_EVENT_SEQ = 3
IR_UPTIME_S = 4
IR_UPTIME_MS = 5
IR_EVENT_BASE = 10
IR_EVENT_REGS_PER_SLOT = 3
EVENT_WINDOW = 8

# Holding registers (FC03 / FC06 / FC16)
HR_UNLOCK_TIME_S = 0
HR_LOCKOUT_THRESHOLD = 1
HR_LOCKOUT_TIME_S = 2
HR_HELD_OPEN_TIME_S = 3
HR_PIN_BASE = 10
MAX_USERS = 8
HR_SIM_KEYPAD = 100
HR_SIM_DOOR_SENSOR = 101

EMPTY_PIN = 0xFFFF
NO_DATA = 0xFFFF

CONFIG_REGISTERS = {
    "unlock_time_s": HR_UNLOCK_TIME_S,
    "lockout_threshold": HR_LOCKOUT_THRESHOLD,
    "lockout_time_s": HR_LOCKOUT_TIME_S,
    "held_open_time_s": HR_HELD_OPEN_TIME_S,
}


class State(IntEnum):
    LOCKED = 0
    UNLOCKED = 1
    LOCKED_OUT = 2


class EventCode(IntEnum):
    NONE = 0
    POWER_UP = 1
    ACCESS_GRANTED = 2
    ACCESS_DENIED = 3
    LOCKOUT_STARTED = 4
    LOCKOUT_ENDED = 5
    DENIED_LOCKED_OUT = 6
    REMOTE_UNLOCK = 7
    RELOCKED = 8
    DOOR_OPENED = 9
    DOOR_CLOSED = 10
    DOOR_FORCED_OPEN = 11
    DOOR_HELD_OPEN = 12
    CONFIG_CHANGED = 13


class ModbusExceptionCode(IntEnum):
    ILLEGAL_FUNCTION = 1
    ILLEGAL_DATA_ADDRESS = 2
    ILLEGAL_DATA_VALUE = 3
    SERVER_DEVICE_FAILURE = 4
