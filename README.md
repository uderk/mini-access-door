# Mini Access Door

A small access control device (keypad, lock, door sensor, LEDs) that speaks **Modbus**, built **simulation-first**:

| Stage | Device runs as | Transport | Status |
|---|---|---|---|
| **A** | C++ simulator on the PC | Modbus TCP | ✅ done |
| **B** | Real firmware on a virtual Arduino Mega (Wokwi) | Modbus | planned |
| **C** | Real firmware on a real Arduino Mega 2560 | Modbus RTU over USB serial | planned |

**One test suite runs against every stage.** Where results differ, the simulation and reality differ, and that gap is measured and documented.

## Structure

```
firmware/                    PlatformIO project (C++)
  lib/door_core/             device logic + Modbus PDU handling (hardware-independent)
  src/sim/                   Stage A: PC simulator with Modbus TCP server
  test/                      C++ unit tests (Unity), run on the PC
python/                      Modbus master + system tests (Python)
  door_master/               client library and command-line tool
  tests/                     pytest + Hypothesis tests against the device
docs/
  register-map.md            the Modbus interface
  learning-notes.md          design questions and exercises
```

## Quick start

Requirements: PlatformIO, a GCC compiler (Windows: MinGW-w64), Python 3.10+.

```bash
# 1. C++ unit tests (logic only, no network)
cd firmware
pio test -e native

# 2. Build the simulator
pio run -e sim

# 3. Python environment
cd ../python
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 4. System tests (each test starts its own simulator)
pytest
```

## Play with it

Terminal 1, start the simulator (it prints every event):
```bash
firmware/.pio/build/sim/program.exe --port 5020
```

Terminal 2, control it:
```bash
cd python
python -m door_master pin 0 1234      # enrol user 0 with PIN 1234
python -m door_master keys 1234#      # type on the keypad
python -m door_master door open       # open the door
python -m door_master status
python -m door_master events
python -m door_master watch           # live event stream
```

## Run the tests against another device

```bash
DOOR_TARGET=192.168.1.50:502 pytest   # PowerShell: $env:DOOR_TARGET="..."; pytest
```

## Test counts

- C++ unit tests: 29 (`pio test -e native`)
- Python system tests: 27 (`pytest`), including 3 Hypothesis property tests
