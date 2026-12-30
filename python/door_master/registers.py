"""Register map of the mini access door.

Mirrors firmware/lib/door_core/RegisterMap.h and DoorController.h.
If you change one side, change the other (and docs/register-map.md).
"""

from enum import IntEnum

FIRMWARE_VERSION = 0x0100

# Discrete inputs (function code 02)
DISCRETE_INPUT_LOCK_ENGAGED = 0
DISCRETE_INPUT_DOOR_OPEN = 1
DISCRETE_INPUT_LOCKED_OUT = 2
DISCRETE_INPUT_LED_GREEN = 3
DISCRETE_INPUT_LED_RED = 4
DISCRETE_INPUT_COUNT = 5  # how many discrete inputs (0..4), not an address

# Coils (function codes 01 / 05)
COIL_REMOTE_UNLOCK = 0
COIL_COUNT = 1  # how many coils (only 0), not an address

# Input registers (function code 04)
INPUT_REG_FW_VERSION = 0
INPUT_REG_STATE = 1
INPUT_REG_FAILED_ATTEMPTS = 2
INPUT_REG_EVENT_SEQ = 3
INPUT_REG_UPTIME_S = 4
INPUT_REG_EVENT_BASE = 10
INPUT_REG_EVENT_REGS_PER_SLOT = 3
EVENT_WINDOW = 8

# Holding registers (function codes 03 / 06 / 16)
HOLDING_REG_UNLOCK_TIME_S = 0
HOLDING_REG_LOCKOUT_THRESHOLD = 1
HOLDING_REG_LOCKOUT_TIME_S = 2
HOLDING_REG_HELD_OPEN_TIME_S = 3
HOLDING_REG_PIN_BASE = 10
MAX_USERS = 8
MAX_PIN = 9999  # the largest PIN (kMaxPin in the firmware)
# A half-typed PIN is discarded after this long without a digit (kKeypadTimeoutMs in the firmware).
KEYPAD_TIMEOUT_MS = 5000
# After a wrong PIN the red LED blinks this long (kWrongPinBlinkMs in the firmware).
WRONG_PIN_BLINK_MS = 1000
# CONFIG_CHANGED event data: 0..len(CONFIG_REGISTERS)-1 = the config register, PIN_SLOT_EVENT_DATA + s = PIN slot s.
PIN_SLOT_EVENT_DATA = 0x100
HOLDING_REG_SIM_KEYPAD = 100
HOLDING_REG_SIM_DOOR_SENSOR = 101
HOLDING_REG_SIM_FACTORY_RESET = 102

EMPTY_PIN = 0xFFFF
NO_DATA = 0xFFFF

CONFIG_REGISTERS = {
    "unlock_time_s": HOLDING_REG_UNLOCK_TIME_S,
    "lockout_threshold": HOLDING_REG_LOCKOUT_THRESHOLD,
    "lockout_time_s": HOLDING_REG_LOCKOUT_TIME_S,
    "held_open_time_s": HOLDING_REG_HELD_OPEN_TIME_S,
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
