# Mini Access Door

Learning project: an access-control door (keypad, lock, door sensor) speaking Modbus, built simulation-first.
Stage A = PC simulator over Modbus TCP (done). Stage B = Wokwi virtual Arduino Mega. Stage C = real Mega 2560, Modbus RTU over USB serial.
The same Python test suite must run against every stage; differences between stages are findings, not noise.

## Commands

```
cd firmware && pio test -e native       # C++ unit tests
cd firmware && pio run -e sim           # build simulator -> .pio/build/sim/program.exe
cd python && .venv\Scripts\python -m pytest   # system tests (each test starts its own simulator)
cd python && .venv\Scripts\ruff check --fix . && .venv\Scripts\ruff format .   # Python lint + format
cd firmware && cppcheck --std=c++11 --enable=warning,style,performance,portability --inline-suppr --error-exitcode=1 --quiet lib/door_core src test
```

- `pio` may not be on PATH: use `%USERPROFILE%\.platformio\penv\Scripts\pio.exe`.
- GCC is MinGW (WinLibs, installed via winget). Shells started before the install don't have it on PATH: reload PATH from the registry.
- A running `program.exe` locks the build output: stop it before rebuilding.
- Run the tests after every change to `firmware/lib/door_core` or `python/`.
- CI also runs ruff and cppcheck (stage 0); run them before pushing. Silence a false positive only with a comment saying why.
- Tests run in random order (`pytest-randomly`) and 4 at a time (`pytest-xdist`); the run prints its seed.
  Which tests run side by side is decided at run time, so to replay an order run serially:
  `-n 0 --randomly-seed=<seed>` (or `--randomly-seed=last`); compare with the file order using `-p no:randomly`.
  `-n 0` is also the way to run serially for a debugger.
- Modbus RTU instead of TCP: `DOOR_FRAMING=rtu` (the simulator then runs with `--rtu`: RTU frames over
  TCP, the framing of Wokwi and the Mega). CI runs the system tests with both.
- Wokwi (Stage B): build with `cd firmware && pio run -e wokwi`, start the simulation in VS Code
  (F1 "Wokwi: Start Simulator"), then `DOOR_TARGET=rfc2217://localhost:4000`. Keep the Wokwi tab visible:
  a hidden tab pauses the simulation, and the tests then fail with "no response".
- Run against another device: `DOOR_TARGET=host:port`. Tests marked `sim_only` are skipped there, and
  tests run one at a time (conftest.py switches parallel runs off: it is one door).

## Rules for this codebase

- `firmware/lib/door_core` must stay portable to the Arduino Mega (AVR): C++11, no STL, no exceptions, no heap allocation, no hardware or OS calls. Time comes in as `nowMs` parameters.
- Hardware, sockets, clocks and console output belong in thin adapters (`src/sim/`, later `src/mega/`), never in `door_core`.
- Registers 100–102 are simulation hooks; they must stay disabled on real hardware (`simHooks = false`).

## Review rules

The AI reviewer checks every pull request against these rules, and so should anyone writing code here.
All of them are must-rules.

### Tests and reports (python/tests)

1. Every test has a docstring whose first line is a plain-language title that someone who doesn't read code
   can follow: it describes behaviour ("Wrong PIN is denied and counted as a failed attempt"), with no
   register numbers, hex values or function names. This applies to protocol tests too. It becomes the Title
   column of the HTML report.
2. Test function names describe the same behaviour as the title, in words: `test_wrong_pin_denied`,
   not `test_1` or `test_fc06_hr_10`. The same applies to C++ unit tests.
3. Parametrized tests have readable `ids=` ("unlock time 0 s"), never the default `value0-value1`.
   Hypothesis tests generate their cases and need no ids.
4. Every action the test is about is checked before and after, so the report reads before → action → after.
   Setup steps don't need it; in a chain, one step's after-check is the next step's before-check.
5. Steps go through DoorClient helpers, which log in words. Raw register reads and writes belong only in
   `test_protocol.py`.
6. Codes are shown and asserted as names (`State`, `EventCode`), never as bare numbers like `data=259`.
7. No fixed `time.sleep()` in tests to wait for the device: use `door.wait_for(..., what="...")`. The only
   exceptions are a check that something does *not* happen within a time, and waiting out a device timer
   that has no visible effect; both need a comment saying why.
8. Tests stay target-independent: they reach the device only through DoorClient helpers and the fixtures.
   Setting normal registers (config, PINs) through helpers is fine on every target. Simulation inputs
   (registers 100 and up) each get a DoorClient helper; tests never write them directly. A test that only
   makes sense on the simulator (fault injection, timing tricks) is marked `@pytest.mark.sim_only` so it is
   skipped on other targets. No Windows paths, simulator file names or simulator console output in tests.

### Tests are independent

9. Each test creates its own preconditions, itself or through the fixtures it requests. It never relies on
   what another test did.
10. A test passes alone, in any order and in parallel. Random order (`pytest-randomly`) and parallel runs
    (`pytest-xdist`, `-n 4`) stay on in `pytest.ini` and CI; turning them off or pinning a seed is not allowed.
    Parallel runs are for the simulator; against a running device (`DOOR_TARGET`) tests run one at a time,
    and `conftest.py` does that by itself.
11. Tests share things only through fixtures (with the scope they need), never through module variables that
    a fixture or a test sets. Shared objects are read-only; one that tests change needs a reset before each
    use (see `shared_door`). Module-level constants are fine if nothing changes them. Files a test writes go
    to its own `tmp_path`.
12. Device tests use the `door` or `raw_door` fixture, never their own simulator or `DoorClient`: each test
    gets a fresh device and its log in the report. Cleanup lives in fixtures, never at the end of a test,
    so it also runs when the test fails. Tests that need no device (like `test_client_events.py`) may use a
    fake client instead.
13. The only exception to a fresh device is `shared_door`, and only for Hypothesis tests. Every example starts
    with the shared reset from `conftest.py` (`reset_shared_door()`), whose docstring says what it does not
    reset. These tests have no device log per example; Hypothesis reports the failing example instead.

### Changes

14. New or changed behaviour comes with tests in the same PR: `door_core` gets a C++ unit test, behaviour
    visible over Modbus also gets a system test, and `DoorClient` logic gets a Python test. A bug fix comes
    with a test that reproduces the bug: it sets up the scenario that was broken and asserts the correct
    behaviour. A refactoring keeps the existing tests and their assertions unchanged.
15. A change to the register map updates all three copies in the same PR: `RegisterMap.h`,
    `python/door_master/registers.py`, `docs/register-map.md`. A change in what a register or event means
    also updates `docs/register-map.md`.
    `test_register_map_sync.py` checks the two code copies against each other; the doc is the reviewer's job.

### Naming

17. Names say what something is, in words. Register constants start with the Modbus table they belong to:
    `DISCRETE_INPUT_`, `COIL_`, `INPUT_REG_`, `HOLDING_REG_` (never `DI_`, `CO_`, `IR_`, `HR_`). A `_COUNT`
    constant is a number of items, not an address, and says so in a comment. Variables, parameters and
    functions get meaningful names, in Python and C++: no single letters and no made-up abbreviations; common
    ones (REG, PIN, LED, FW, SIM, and the Modbus terms PDU and MBAP) are fine. Other Modbus abbreviations are
    spelled out (`functionCode`, `address`, `quantity`, `request`, `response`, `exceptionCode`); the glossary
    at the top of `ModbusPdu.cpp` maps them. A single letter is allowed only as a loop counter (`i`) or as the
    item of a one-line loop or comprehension whose collection has a clear name (`[e.seq for e in events]`);
    `for s in range(3)` is not clear, `for slot in range(3)` is.

### Not findings

16. Bugs described as exercises in `docs/learning-notes.md` (e.g. A1, no keypad entry timeout) are known and
    intentional: don't report them. A PR that fixes one is reviewed normally.

## How I work with you

- This is a learning project. I want to understand the code, not just receive it: explain the why, and keep explanations in full sentences even when replies are otherwise short.
- The exercises in `docs/learning-notes.md` are mine to solve. Don't fix the bugs they describe (e.g. A1, missing keypad entry timeout) unless I ask; give hints if I ask for help.
- Ask before larger design changes. Commit only when I ask.
- For a bug fix, push the test first and let CI go red, then push the fix: the PR's check history shows the test catches the bug.
- Never push to `main`. Ask before creating a branch; once agreed, commit and push to it yourself.
- I open the pull requests. Create a PR only when I explicitly ask for it; otherwise push the branch and give me the link to open one.

