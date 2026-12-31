"""The register map exists in two code copies: the firmware's C++ headers and the
Python client's registers.py. These tests read the C++ headers as text and check
that both copies agree, so a change on one side only fails CI right away.

docs/register-map.md, the third copy, is checked by the review (rule 15).
No device is needed: these tests only read files.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from enum import IntEnum
from pathlib import Path

import pytest

from door_master import registers
from door_master.client import SERIAL_BAUD_RATE, SERIAL_TIMEOUT_S

log = logging.getLogger("door")

DOOR_CORE = Path(__file__).resolve().parents[2] / "firmware" / "lib" / "door_core"
REGISTER_MAP_H = DOOR_CORE / "RegisterMap.h"
DOOR_CONTROLLER_H = DOOR_CORE / "DoorController.h"
DOOR_CONTROLLER_CPP = DOOR_CORE / "DoorController.cpp"
MEGA_MAIN_CPP = DOOR_CORE.parents[1] / "src" / "mega" / "main.cpp"
MODBUS_RTU_H = DOOR_CORE / "ModbusRtu.h"

REGISTER_PREFIXES = ("DISCRETE_INPUT_", "COIL_", "INPUT_REG_", "HOLDING_REG_")

# Matches one C++ constant, for example:  constexpr uint16_t INPUT_REG_STATE = 1;
CONSTANT_LINE = re.compile(
    r"""
    constexpr \s+ uint(8|16|32)_t \s+   # 'constexpr uint16_t ' (or uint8_t, uint32_t)
    (?P<name> \w+ )                  # the name: INPUT_REG_STATE
    \s* = \s*                        # ' = '
    (?P<value> 0x[0-9A-Fa-f]+ | \d+ )  # the value, hex (0xFFFF) or decimal (1)
    \s* ;                            # ';'
    """,
    re.VERBOSE,
)

# Matches one member line inside an enum, for example:  PowerUp = 1,
ENUM_MEMBER = re.compile(r"(?P<name> \w+ ) \s* = \s* (?P<value> \d+ )", re.VERBOSE)

# Matches one line of a name function, for example:  case EventCode::AccessGranted: return "ACCESS_GRANTED";
NAME_CASE = re.compile(
    r"""
    case \s+ (?P<enum> \w+ ) :: (?P<member> \w+ ) \s* : \s*   # 'case EventCode::AccessGranted:'
    return \s+ " (?P<name> [^"]* ) " \s* ;                     # 'return "ACCESS_GRANTED";'
    """,
    re.VERBOSE,
)


def _constants(header: Path) -> dict[str, int]:
    """All constants of a C++ header.

    constexpr uint16_t INPUT_REG_STATE = 1;          ->  {"INPUT_REG_STATE": 1}
    constexpr uint16_t kEmptyPin = 0xFFFF;    ->  {"kEmptyPin": 65535}
    """
    constants = {}
    for match in CONSTANT_LINE.finditer(header.read_text()):
        constants[match["name"]] = int(match["value"], 0)  # base 0: understands both 0xFFFF and 1
    return constants


def _upper_snake(camel_case: str) -> str:
    """PowerUp -> POWER_UP: an underscore before every capital letter except the first."""
    result = ""
    for i, char in enumerate(camel_case):
        if char.isupper() and i > 0:
            result += "_"
        result += char.upper()
    return result


def _enum(header: Path, enum_name: str) -> dict[str, int]:
    """Members of one C++ enum, with names converted to Python style.

    enum class State : uint8_t {
      Locked = 0,
      LockedOut = 2,   // a comment
    };                                  ->  {"LOCKED": 0, "LOCKED_OUT": 2}
    """
    text = header.read_text()
    start = text.find(f"enum class {enum_name} ")
    assert start != -1, f"enum class {enum_name} not found in {header.name}"
    body = text[text.index("{", start) + 1 : text.index("};", start)]  # between '{' and '};'

    members = {}
    for match in ENUM_MEMBER.finditer(body):
        members[_upper_snake(match["name"])] = int(match["value"])
    return members


def _names(function: str, enum_name: str) -> list[tuple[str, int]]:
    """The names one firmware name function returns, each with the code it belongs to.

    const char* eventName(EventCode code) {
      case EventCode::AccessGranted: return "ACCESS_GRANTED";   ->  [("ACCESS_GRANTED", 2), ...]
    """
    text = DOOR_CONTROLLER_CPP.read_text()
    start = text.find(f"const char* {function}(")
    assert start != -1, f"{function}() not found in {DOOR_CONTROLLER_CPP.name}"
    body = text[start : re.search(r"^}", text[start:], re.MULTILINE).start() + start]  # up to the closing '}'

    codes = _enum(DOOR_CONTROLLER_H, enum_name)  # {"ACCESS_GRANTED": 2, ...}, keyed by member
    names = []
    for match in NAME_CASE.finditer(body):
        assert match["enum"] == enum_name, f"{function}() has a case for {match['enum']}::{match['member']}"
        names.append((match["name"], codes[_upper_snake(match["member"])]))
    return names


def _registers_in_python() -> dict[str, int]:
    """All register constants of registers.py: the names that start with one of REGISTER_PREFIXES."""
    found = {}
    for name, value in vars(registers).items():
        if name.startswith(REGISTER_PREFIXES) and isinstance(value, int):
            found[name] = value
    return found


def _registers_in_firmware() -> dict[str, int]:
    """All register constants of RegisterMap.h.

    The firmware has no constant per config register: it addresses them as
    HOLDING_REG_CONFIG_BASE + ConfigField. So HOLDING_REG_CONFIG_BASE is replaced by one HOLDING_REG_<FIELD>
    per config field (HOLDING_REG_UNLOCK_TIME_S = 0 + 0, ...), the way registers.py names them.
    """
    found = {}
    for name, value in _constants(REGISTER_MAP_H).items():
        if name.startswith(REGISTER_PREFIXES):
            found[name] = value

    config_base = found.pop("HOLDING_REG_CONFIG_BASE")
    for field, offset in _enum(DOOR_CONTROLLER_H, "ConfigField").items():
        found[f"HOLDING_REG_{field}"] = config_base + offset
    return found


def _differences(firmware: dict[str, int], python: dict[str, int]) -> list[str]:
    """Every name that differs between the two sides, as a readable line."""
    lines = []
    for name in sorted(firmware.keys() | python.keys()):
        if name not in python:
            lines.append(f"{name}: only in the firmware ({firmware[name]})")
        elif name not in firmware:
            lines.append(f"{name}: only in Python ({python[name]})")
        elif firmware[name] != python[name]:
            lines.append(f"{name}: firmware has {firmware[name]}, Python has {python[name]}")
    return lines


def test_registers_match_between_firmware_and_python():
    """The Python client and the firmware list the same registers at the same addresses"""
    firmware, python = _registers_in_firmware(), _registers_in_python()
    log.info("comparing %d firmware registers with %d Python registers", len(firmware), len(python))

    differences = _differences(firmware, python)

    assert not differences, "register map out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d registers match", len(firmware))


@pytest.mark.parametrize(
    "enum_name, python_enum",
    [("State", registers.State), ("EventCode", registers.EventCode)],
    ids=["door states", "event codes"],
)
def test_codes_match_between_firmware_and_python(enum_name: str, python_enum: type[IntEnum]):
    """The Python client and the firmware use the same numbers for each code"""
    firmware = _enum(DOOR_CONTROLLER_H, enum_name)
    python = {member.name: member.value for member in python_enum}
    log.info("comparing %d codes", len(firmware))

    differences = _differences(firmware, python)

    assert not differences, "codes out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d codes match", len(firmware))


def test_sizes_and_special_values_match_between_firmware_and_python():
    """The Python client and the firmware agree on sizes and special values"""
    constants = _constants(REGISTER_MAP_H) | _constants(DOOR_CONTROLLER_H)
    firmware = {
        "firmware version": constants["kFirmwareVersion"],
        "event window size": constants["kEventWindow"],
        "number of PIN slots": constants["kMaxUsers"],
        "number of config registers": constants["kConfigFieldCount"],
        "empty PIN marker": constants["kEmptyPin"],
        "no-data marker": constants["kNoData"],
        "keypad timeout (ms)": constants["kKeypadTimeoutMs"],
        "wrong-PIN blink (ms)": constants["kWrongPinBlinkMs"],
        "PIN slot event data": constants["kPinSlotEventData"],
        "largest PIN": constants["kMaxPin"],
    }
    python = {
        "firmware version": registers.FIRMWARE_VERSION,
        "event window size": registers.EVENT_WINDOW,
        "number of PIN slots": registers.MAX_USERS,
        "number of config registers": len(registers.CONFIG_REGISTERS),
        "empty PIN marker": registers.EMPTY_PIN,
        "no-data marker": registers.NO_DATA,
        "keypad timeout (ms)": registers.KEYPAD_TIMEOUT_MS,
        "wrong-PIN blink (ms)": registers.WRONG_PIN_BLINK_MS,
        "PIN slot event data": registers.PIN_SLOT_EVENT_DATA,
        "largest PIN": registers.MAX_PIN,
    }
    log.info("comparing %s", ", ".join(firmware))

    differences = _differences(firmware, python)

    assert not differences, "values out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d values match", len(firmware))


@pytest.mark.parametrize(
    "function, enum_name, python_enum",
    [("stateName", "State", registers.State), ("eventName", "EventCode", registers.EventCode)],
    ids=["state names", "event names"],
)
def test_names_match_between_firmware_and_python(function: str, enum_name: str, python_enum: type[IntEnum]):
    """The firmware calls each state and event by the same name as the Python client"""
    names = _names(function, enum_name)
    log.info("comparing %d names", len(names))

    firmware = dict(names)
    python = {member.name: member.value for member in python_enum}
    differences = _differences(firmware, python)
    counts = Counter(name for name, _ in names)
    differences += [f"{name}: returned for {count} codes" for name, count in sorted(counts.items()) if count > 1]

    assert not differences, "names out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d names match", len(firmware))


def test_serial_speed_matches_between_firmware_and_python():
    """The Python client and the Mega firmware use the same serial speed"""
    match = re.search(r"const unsigned long kBaudRate = (\d+);", MEGA_MAIN_CPP.read_text())
    assert match, f"kBaudRate not found in {MEGA_MAIN_CPP.name}"
    firmware = int(match[1])
    log.info("firmware %d baud, Python %d baud", firmware, SERIAL_BAUD_RATE)

    assert firmware == SERIAL_BAUD_RATE, f"serial speed out of sync: firmware {firmware}, Python {SERIAL_BAUD_RATE}"


def test_device_drops_an_unfinished_request_before_the_client_retries():
    """The device gives up a half-received request before the client sends it again"""
    device_ms = _constants(MODBUS_RTU_H)["kIncompleteFrameTimeoutMs"]
    client_ms = SERIAL_TIMEOUT_S * 1000
    log.info("device gives up after %d ms, client retries after %d ms", device_ms, client_ms)

    # Otherwise the retry is glued to the stale bytes, fails its CRC too, and one lost byte costs two tries.
    assert device_ms < client_ms, f"device limit {device_ms} ms must stay below the client timeout {client_ms:.0f} ms"
