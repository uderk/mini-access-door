"""Test fixtures: start a fresh simulator for each test and connect to it.

Target selection (environment variable DOOR_TARGET):
    unset / "sim"   start the C++ simulator (default, Stage A)
    "host:port"     use a device that is already running, over TCP (a second
                    simulator, or a TCP gateway to the real Mega)
    a serial port   use a device on a serial port, always with Modbus RTU:
                    "rfc2217://localhost:4000" (Wokwi in Stage B), "COM3" or
                    "/dev/ttyACM0" (the real Mega in Stage C)
    A running device is put back into its factory state through the
    factory-reset test hook before each test, so every test still starts fresh.

Framing (environment variable DOOR_FRAMING):
    unset / "tcp"   Modbus TCP (default)
    "rtu"           Modbus RTU frames over the same TCP connection, as on the
                    serial line of Wokwi and the Mega; the simulator runs with --rtu

The same tests should run against every target. Where they don't, we have
found a difference between simulation and reality, which is the point of Stage C.

Parallel runs (-n 4 in pytest.ini) are only for the simulator, where every test
has its own. Against a device that is already running, tests run one at a time.
"""

from __future__ import annotations

import html
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fresh_device import reset_running_device
from targets import is_serial_target

from door_master import DoorClient, State

try:
    import pytest_html
except ImportError:  # the suite also runs without the HTML report
    pytest_html = None

log = logging.getLogger("door")
logging.getLogger("pymodbus").setLevel(logging.WARNING)  # keep the report about the door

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

    def __init__(self, log_path: Path, rtu: bool = False):
        exe = Path(os.environ.get("DOOR_SIM_EXE", DEFAULT_SIM))
        if not exe.exists():
            pytest.exit(f"simulator not found: {exe}\nBuild it first: cd firmware && pio run -e sim", 2)
        self.port = _free_port()
        self.log_path = log_path
        # Open for the simulator's whole life, closed in stop(): a `with` block can't span that.
        self._log = open(log_path, "w")  # noqa: SIM115
        args = [str(exe), "--port", str(self.port)] + (["--rtu"] if rtu else [])
        self.proc = subprocess.Popen(args, stdout=self._log, stderr=subprocess.STDOUT)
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


def _framing() -> str:
    """The Modbus framing of this run: "tcp" (the default) or "rtu"."""
    framing = os.environ.get("DOOR_FRAMING", "tcp")
    if framing not in ("tcp", "rtu"):
        pytest.exit(f"DOOR_FRAMING must be 'tcp' or 'rtu', not {framing!r}", 2)
    return framing


def _connect(host: str, port: int) -> DoorClient:
    client = DoorClient(host, port, framing=_framing())
    if not client.connect():
        raise RuntimeError(f"cannot connect to {host}:{port}")
    return client


def _target() -> str:
    """The target of this run: "sim" (the default), "host:port" of a device that is already running,
    or a serial port: a pyserial URL with "://" like "rfc2217://localhost:4000" (Wokwi), or a port
    name like "COM3" or "/dev/ttyACM0" (the real Mega). Serial targets always use Modbus RTU.

    The one place that reads DOOR_TARGET, so the fixture, the serial-run switch and the sim_only skip
    always agree.
    """
    return os.environ.get("DOOR_TARGET", "sim")


def _external_target() -> bool:
    return _target() != "sim"


def _start_target(log_path: Path):
    """Returns (client, stop_callback)."""
    target = _target()
    if target == "sim":
        sim = Simulator(log_path, rtu=_framing() == "rtu")
        log.info("started a fresh simulator on port %d", sim.port)
        client = _connect("127.0.0.1", sim.port)
        return client, sim.stop
    if is_serial_target(target):
        log.info("using the device on the serial port %s (Modbus RTU)", target)
        client = DoorClient(serial_url=target)
        if not client.connect():
            raise RuntimeError(f"cannot open the serial port {target}")
    else:
        host, port = target.rsplit(":", 1)
        log.info("using the device at %s:%s", host, port)
        client = _connect(host, int(port))
    reset_running_device(client)  # a fresh device for this test, like a new simulator
    return client, lambda: None


@pytest.fixture
def raw_door(request, tmp_path):
    """A fresh door with factory settings."""
    log_path = tmp_path / "simulator.log"
    request.node.device_log = log_path  # attached to the HTML report after the test
    client, stop = _start_target(log_path)
    yield client
    client.close()
    stop()


@pytest.fixture
def framing() -> str:
    """The Modbus framing of this run, "tcp" or "rtu": DOOR_FRAMING, and always "rtu" on a serial port."""
    return "rtu" if is_serial_target(_target()) else _framing()


@pytest.fixture
def door(raw_door):
    """A fresh door with short timers, for fast tests."""
    log.info("setting short timers for the test")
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


@pytest.fixture(scope="module")
def reset_shared_door(shared_door):
    """Returns the reset that every Hypothesis example calls first on `shared_door`.

    It clears all PINs and any lockout, so examples don't influence each other.
    What it does NOT reset:
    - the door is left UNLOCKED, never LOCKED: remote unlock is the only fast way to
      clear the failure counter. PIN checking doesn't depend on that today;
      test_access.py covers the LOCKED state with a fresh door.
    - the event log keeps growing across examples: compare events with
      `latest_event()` or `events(since=...)`, never by position or count.
    - the door sensor and config stay as the previous example left them.
      No property test changes them today.
    """

    def reset() -> None:
        shared_door.clear_pins()
        shared_door.remote_unlock()  # also resets the failed-attempt counter
        assert shared_door.state() == State.UNLOCKED  # make the assumption visible

    return reset


# ---- One test at a time against a running device -------------------------------
# pytest.ini runs 4 tests in parallel (pytest-xdist). That's safe on the simulator,
# where every test starts its own. A running device is one door: parallel tests
# would press keys and reset PINs on it at the same time. So with DOOR_TARGET set,
# the run switches to one worker, whatever -n says. This runs before xdist starts.


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    """One worker against a running device: it is one door.

    Must stay a tryfirst pytest_cmdline_main hook: that is where xdist turns -n into workers. In
    pytest_configure or later the workers are already planned and this has no effect.
    test_parallel_runs.py checks it.
    """
    if _external_target():
        config.option.numprocesses = 0


def pytest_report_header(config):
    serial = is_serial_target(_target())
    lines = ["Modbus RTU over a serial port" if serial else f"DOOR_FRAMING={_framing()}"]
    if _external_target():
        lines.append(f"DOOR_TARGET={_target()}: a running device, so tests run one at a time")
    return lines


# ---- Simulator-only tests -----------------------------------------------------
# @pytest.mark.sim_only: the test needs something only the simulator can do
# (fault injection, timing tricks). It is skipped when DOOR_TARGET points to
# another device, and the report says so.


def pytest_collection_modifyitems(config, items):
    target = _target()
    if target == "sim":
        return
    skip = pytest.mark.skip(reason=f"simulator only (DOOR_TARGET={target})")
    for item in items:
        if "sim_only" in item.keywords:
            item.add_marker(skip)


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
    report = outcome.get_result()
    report.title = _title(item)

    # After teardown the simulator has stopped and its event log is complete:
    # show it in the report next to the test's own log.
    device_log = getattr(item, "device_log", None)
    if pytest_html and call.when == "teardown" and device_log and device_log.exists():
        text = device_log.read_text(errors="replace").strip() or "(no output)"
        block = (
            '<div style="margin:8px 0"><b>Device event log (simulator console)</b>'
            f'<pre style="white-space:pre-wrap">{html.escape(text)}</pre></div>'
        )
        report.extras = getattr(report, "extras", []) + [pytest_html.extras.html(block)]


@pytest.hookimpl(optionalhook=True)
def pytest_html_report_title(report):
    report.title = "Mini Access Door: system tests"


@pytest.hookimpl(optionalhook=True)
def pytest_html_results_table_header(cells):
    cells.insert(1, "<th>Title</th>")


@pytest.hookimpl(optionalhook=True)
def pytest_html_results_table_row(report, cells):
    cells.insert(1, f"<td>{html.escape(getattr(report, 'title', ''))}</td>")
