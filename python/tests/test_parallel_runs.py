"""The test run itself: parallel on the simulator, one test at a time against a running device.

pytest.ini runs 4 tests in parallel. Against a device that is already running (DOOR_TARGET),
conftest.py must switch that off, or four tests would press keys on one door at the same time.
These tests start pytest as a separate process on the register-map tests, which need no device,
and read its header. No device is needed.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("door")

PYTHON_DIR = Path(__file__).resolve().parents[1]
DEVICE_FREE_TESTS = "tests/test_register_map_sync.py"


def _run_pytest(tmp_path: Path, door_target: str | None) -> str:
    """Runs the device-free tests in a new pytest process and returns its output."""
    env = dict(os.environ)
    env.pop("DOOR_TARGET", None)
    if door_target:
        env["DOOR_TARGET"] = door_target
    command = [
        sys.executable,
        "-m",
        "pytest",
        DEVICE_FREE_TESTS,
        "-p",
        "no:cacheprovider",
        f"--html={tmp_path / 'report.html'}",  # keep the main report untouched
    ]
    log.info("running pytest %s", f"with DOOR_TARGET={door_target}" if door_target else "on the simulator")
    result = subprocess.run(command, cwd=PYTHON_DIR, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, f"pytest failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def test_simulator_runs_use_parallel_workers(tmp_path):
    """Without a target device, tests run in parallel"""
    output = _run_pytest(tmp_path, door_target=None)

    assert "4 workers" in output


def test_runs_against_a_running_device_use_one_worker(tmp_path):
    """Against a device that is already running, tests run one at a time"""
    output = _run_pytest(tmp_path, door_target="127.0.0.1:1")  # never contacted: these tests need no device

    assert "a running device, so tests run one at a time" in output
    assert "workers" not in output
