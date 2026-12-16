# Mini Access Door

Learning project: an access-control door (keypad, lock, door sensor) speaking Modbus, built simulation-first.
Stage A = PC simulator over Modbus TCP (done). Stage B = Wokwi virtual Arduino Mega. Stage C = real Mega 2560, Modbus RTU over USB serial.
The same Python test suite must run against every stage; differences between stages are findings, not noise.

## Commands

```
cd firmware && pio test -e native       # C++ unit tests
cd firmware && pio run -e sim           # build simulator -> .pio/build/sim/program.exe
cd python && .venv\Scripts\python -m pytest   # system tests (each test starts its own simulator)
```

- `pio` may not be on PATH: use `%USERPROFILE%\.platformio\penv\Scripts\pio.exe`.
- GCC is MinGW (WinLibs, installed via winget). Shells started before the install don't have it on PATH: reload PATH from the registry.
- A running `program.exe` locks the build output: stop it before rebuilding.
- Run the tests after every change to `firmware/lib/door_core` or `python/`.

## Rules for this codebase

- `firmware/lib/door_core` must stay portable to the Arduino Mega (AVR): C++11, no STL, no exceptions, no heap allocation, no hardware or OS calls. Time comes in as `nowMs` parameters.
- Hardware, sockets, clocks and console output belong in thin adapters (`src/sim/`, later `src/mega/`), never in `door_core`.
- The register map exists in three places that must stay in sync: `RegisterMap.h`, `python/door_master/registers.py`, `docs/register-map.md`.
- Registers 100–101 are simulation hooks; they must stay disabled on real hardware (`simHooks = false`).
- Every Python test starts with a one-line docstring title in plain language, written for a PO rather than a developer (e.g. "Wrong PIN is denied and counted as a failed attempt"). It is shown as the title in the HTML report (`python/reports/report.html`). Parametrized tests get readable `ids=[...]`.

## Review rules

The AI reviewer checks every pull request against these rules, and so should anyone writing code here.

### Tests and reports (python/tests)

- Every test has a docstring whose first line is a plain-language title that someone who doesn't read code
  can follow: it describes behaviour ("Wrong PIN is denied and counted as a failed attempt"), with no
  register numbers, hex values or function names. It becomes the Title column of the HTML report.
- Test function names describe the behaviour in words and match the title: `test_wrong_pin_denied`,
  not `test_1` or `test_fc06_hr_10`. The same applies to C++ unit tests.
- Parametrized tests have readable `ids=` ("unlock time 0 s"), never the default `value0-value1`.
- Every state-changing action is checked before and after, so the report reads before → action → after.
- Steps go through DoorClient helpers, which log in words. Raw register reads and writes belong only in
  `test_protocol.py`. Codes are shown as names (`State`, `EventCode`), never as bare numbers like `data=259`.
- No fixed `time.sleep()` to wait for the device: use `door.wait_for(..., what="...")`, which names what
  it waits for in the report.
- Tests stay target-independent (simulator, Wokwi, real Mega): nothing that only works on the simulator or on Windows.

### Tests are independent

- Each test creates its own preconditions (PINs, config, state). It never relies on what another test did.
- A test passes alone, first, last or in any order. `pytest-randomly` shuffles the order on every run;
  a failure that depends on the order is a coupling bug. The run prints its seed: replay the same order with
  `--randomly-seed=<seed>` (or `--randomly-seed=last`), and compare with the file order using `-p no:randomly`.
- No shared mutable state between tests: no module-level lists or dicts that tests write to, no globals,
  no files written by one test and read by another.
- Device tests use the `door` or `raw_door` fixture: a fresh simulator per test, its log attached to the report.
  Cleanup lives in fixtures, never at the end of a test, so it also runs when the test fails.
- The only exception is `shared_door`, and only for Hypothesis tests (one simulator for many examples).
  Every example must call a reset first, and the reset's docstring must say what it does not reset.

### Changes

- New behaviour in `door_core` comes with a C++ unit test; behaviour visible over Modbus also gets a system test.
- A change to registers or behaviour updates `docs/register-map.md` in the same PR.

### Not findings

- Bugs described as exercises in `docs/learning-notes.md` (e.g. A1, no keypad entry timeout) are known and
  intentional. Don't report them and don't fix them.

## How I work with you

- This is a learning project. I want to understand the code, not just receive it: explain the why, and keep explanations in full sentences even when replies are otherwise short.
- The exercises in `docs/learning-notes.md` are mine to solve. Don't fix the bugs they describe (e.g. A1, missing keypad entry timeout) unless I ask; give hints if I ask for help.
- Ask before larger design changes. Commit only when I ask.
- Never push to `main`. Create branches and push them to the remote yourself.
- I open the pull requests. Create a PR only when I explicitly ask for it; otherwise push the branch and give me the link to open one.

