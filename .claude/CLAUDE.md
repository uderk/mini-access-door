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

## Rules for this codebase

- `firmware/lib/door_core` must stay portable to the Arduino Mega (AVR): C++11, no STL, no exceptions, no heap allocation, no hardware or OS calls. Time comes in as `nowMs` parameters.
- Hardware, sockets, clocks and console output belong in thin adapters (`src/sim/`, later `src/mega/`), never in `door_core`.
- The register map exists in three places that must stay in sync: `RegisterMap.h`, `python/door_master/registers.py`, `docs/register-map.md`.
- Registers 100–101 are simulation hooks; they must stay disabled on real hardware (`simHooks = false`).
- Every Python test starts with a one-line docstring title in plain language, written for a PO rather than a developer (e.g. "Wrong PIN is denied and counted as a failed attempt"). It is shown as the title in the HTML report (`python/reports/report.html`). Parametrized tests get readable `ids=[...]`.

## How I work with you

- This is a learning project. I want to understand the code, not just receive it: explain the why, and keep explanations in full sentences even when replies are otherwise short.
- The exercises in `docs/learning-notes.md` are mine to solve. Don't fix the bugs they describe (e.g. A1, missing keypad entry timeout) unless I ask; give hints if I ask for help.
- Ask before larger design changes. Commit only when I ask.
- Never push to `main`. Create branches and push them to the remote yourself.
- I open the pull requests. Create a PR only when I explicitly ask for it; otherwise push the branch and give me the link to open one.

