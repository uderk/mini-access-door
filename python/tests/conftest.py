"""Test fixtures: start a fresh simulator for each test and connect to it.

Target selection (environment variable DOOR_TARGET):
    unset / "sim"   start the C++ simulator (default, Stage A)
    "host:port"     use a device that is already running (Wokwi in Stage B,
                    a TCP gateway to the real Mega in Stage C)

The same tests should run against every target. Where they don't, we have
found a difference between simulation and reality, which is the point of Stage C.
"""

from __future__ import annotations

import html
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from door_master import DoorClient

ROOT = Path(__file__).resolve().parents[2]
EXE_NAME = "program.exe" if sys.platform.startswith("win") else "program"
DEFAULT_SIM = ROOT / "firmware" / ".pio" / "build" / "sim" / EXE_NAME

# Short timers so tests don't wait for the real-world defaults (5 s, 30 s, 10 s).
FAST_CONFIG = {
    "unlock_time_s": 1,
    "lockout_threshold": 3,
    "lockout_time_s": 2,
    "held_open_time_s": 2,
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Simulator:
    """Runs the simulator as a child process; its console output goes to a log file."""

    def __init__(self, log_path: Path):
        exe = Path(os.environ.get("DOOR_SIM_EXE", DEFAULT_SIM))
        if not exe.exists():
            pytest.exit(f"simulator not found: {exe}\nBuild it first: cd firmware && pio run -e sim", 2)
        self.port = _free_port()
        self.log_path = log_path
        self._log = open(log_path, "w")
        self.proc = subprocess.Popen(
            [str(exe), "--port", str(self.port)], stdout=self._log, stderr=subprocess.STDOUT
        )
        self._wait_until_listening()

    def _wait_until_listening(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"simulator exited early, see {self.log_path}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("simulator did not start listening")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._log.close()


def _connect(host: str, port: int) -> DoorClient:
    client = DoorClient(host, port)
    if not client.connect():
        raise RuntimeError(f"cannot connect to {host}:{port}")
    return client


def _start_target(log_path: Path):
    """Returns (client, stop_callback)."""
    target = os.environ.get("DOOR_TARGET", "sim")
    if target == "sim":
        sim = Simulator(log_path)
        client = _connect("127.0.0.1", sim.port)
        return client, sim.stop
    host, port = target.rsplit(":", 1)
    return _connect(host, int(port)), lambda: None


@pytest.fixture
def raw_door(tmp_path):
    """A fresh door with factory settings."""
    client, stop = _start_target(tmp_path / "simulator.log")
    yield client
    client.close()
    stop()


@pytest.fixture
def door(raw_door):
    """A fresh door with short timers, for fast tests."""
    for name, value in FAST_CONFIG.items():
        raw_door.set_config(name, value)
    return raw_door


@pytest.fixture(scope="module")
def shared_door(tmp_path_factory):
    """One door for a whole module (used by Hypothesis, which runs many examples)."""
    client, stop = _start_target(tmp_path_factory.mktemp("sim") / "simulator.log")
    for name, value in FAST_CONFIG.items():
        client.set_config(name, value)
    yield client
    client.close()
    stop()


# ---- HTML report (pytest-html) ---------------------------------------------
# The first line of each test's docstring is its human-readable title.
# The html hooks are optional, so the suite still runs without pytest-html.


def _title(item) -> str:
    func = getattr(item, "function", None)
    doc = ((func.__doc__ if func else None) or "").strip()
    title = doc.splitlines()[0] if doc else item.name
    callspec = getattr(item, "callspec", None)
    if callspec is not None:
        title += f" ({callspec.id})"
    return title


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    outcome.get_result().title = _title(item)


@pytest.hookimpl(optionalhook=True)
def pytest_html_report_title(report):
    report.title = "Mini Access Door: system tests"


@pytest.hookimpl(optionalhook=True)
def pytest_html_results_table_header(cells):
    cells.insert(1, "<th>Title</th>")


@pytest.hookimpl(optionalhook=True)
def pytest_html_results_table_row(report, cells):
    cells.insert(1, f"<td>{html.escape(getattr(report, 'title', ''))}</td>")
