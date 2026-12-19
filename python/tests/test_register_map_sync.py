"""The register map exists in two code copies: the firmware's C++ headers and the
Python client's registers.py. These tests read the C++ headers as text and check
that both copies agree, so a change on one side only fails CI right away.

docs/register-map.md, the third copy, is checked by the review (rule 15).
No device is needed: these tests only read files.
"""

from __future__ import annotations

import logging
import re
from enum import IntEnum
from pathlib import Path

import pytest

from door_master import registers as py

log = logging.getLogger("door")

CORE = Path(__file__).resolve().parents[2] / "firmware" / "lib" / "door_core"
REGISTER_MAP_H = CORE / "RegisterMap.h"
DOOR_CONTROLLER_H = CORE / "DoorController.h"

REGISTER_PREFIXES = ("DI_", "CO_", "IR_", "HR_")


def _constants(header: Path) -> dict[str, int]:
    """`constexpr uint16_t NAME = value;` lines of a header, as {NAME: value}."""
    pattern = r"constexpr\s+uint(?:8|16)_t\s+(\w+)\s*=\s*(0x[0-9A-Fa-f]+|\d+)\s*;"
    return {name: int(value, 0) for name, value in re.findall(pattern, header.read_text())}


def _enum(header: Path, name: str) -> dict[str, int]:
    """Members of `enum class <name>` as {UPPER_SNAKE_NAME: value}: PowerUp -> POWER_UP."""
    body = re.search(rf"enum class {name}\b[^{{]*\{{(.*?)\}};", header.read_text(), re.S)
    assert body, f"enum class {name} not found in {header.name}"
    members = re.findall(r"(\w+)\s*=\s*(\d+)", body.group(1))
    return {re.sub(r"(?<!^)(?=[A-Z])", "_", m).upper(): int(v) for m, v in members}


def _registers_in_python() -> dict[str, int]:
    return {n: v for n, v in vars(py).items() if n.startswith(REGISTER_PREFIXES) and isinstance(v, int)}


def _registers_in_firmware() -> dict[str, int]:
    """Register constants of RegisterMap.h, plus one HR_<FIELD> per config field,
    which the firmware addresses as HR_CONFIG_BASE + ConfigField."""
    regs = {n: v for n, v in _constants(REGISTER_MAP_H).items() if n.startswith(REGISTER_PREFIXES)}
    base = regs.pop("HR_CONFIG_BASE")
    for field, offset in _enum(DOOR_CONTROLLER_H, "ConfigField").items():
        regs[f"HR_{field}"] = base + offset
    return regs


def _differences(firmware: dict[str, int], python: dict[str, int]) -> list[str]:
    both = firmware.keys() & python.keys()
    lines = [f"{n}: firmware has {firmware[n]}, Python has {python[n]}" for n in both if firmware[n] != python[n]]
    lines += [f"{n}: only in the firmware ({firmware[n]})" for n in firmware.keys() - python.keys()]
    lines += [f"{n}: only in Python ({python[n]})" for n in python.keys() - firmware.keys()]
    return sorted(lines)


def test_registers_match_between_firmware_and_python():
    """The Python client and the firmware list the same registers at the same addresses"""
    firmware, python = _registers_in_firmware(), _registers_in_python()
    log.info("comparing %d firmware registers with %d Python registers", len(firmware), len(python))

    differences = _differences(firmware, python)

    assert not differences, "register map out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d registers match", len(firmware))


@pytest.mark.parametrize(
    "enum_name, python_enum",
    [("State", py.State), ("EventCode", py.EventCode)],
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
    c = _constants(REGISTER_MAP_H) | _constants(DOOR_CONTROLLER_H)
    firmware = {
        "firmware version": c["kFirmwareVersion"],
        "event window size": c["kEventWindow"],
        "number of PIN slots": c["kMaxUsers"],
        "number of config registers": c["kConfigFieldCount"],
        "empty PIN marker": c["kEmptyPin"],
        "no-data marker": c["kNoData"],
    }
    python = {
        "firmware version": py.FIRMWARE_VERSION,
        "event window size": py.EVENT_WINDOW,
        "number of PIN slots": py.MAX_USERS,
        "number of config registers": len(py.CONFIG_REGISTERS),
        "empty PIN marker": py.EMPTY_PIN,
        "no-data marker": py.NO_DATA,
    }
    log.info("comparing %s", ", ".join(firmware))

    differences = _differences(firmware, python)

    assert not differences, "values out of sync:\n  " + "\n  ".join(differences)
    log.info("all %d values match", len(firmware))
