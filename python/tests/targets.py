"""What kind of device DOOR_TARGET names. A plain module, not a test file: conftest.py uses it,
and test_fixtures.py tests it (a conftest is loaded by pytest and shouldn't be imported by tests).
"""

from __future__ import annotations

import re


def is_serial_target(target: str) -> bool:
    """A serial port: a pyserial URL ("rfc2217://localhost:4000", Wokwi), a Windows port name
    ("COM3"), or a Linux device ("/dev/ttyACM0"). Anything else, like "compute01:502", is host:port."""
    return "://" in target or re.fullmatch(r"COM\d+", target, re.IGNORECASE) is not None or target.startswith("/dev/")
