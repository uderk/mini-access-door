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
  door_web/                  web backend: saved users, and their PINs kept in the door
  tests/                     pytest + Hypothesis tests against the device and the backend
docker/                      Dockerfiles of the simulator and the backend (see compose.yaml)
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

# 4. PostgreSQL for the web backend's tests (Docker Desktop must be running)
docker compose up -d db

# 5. System tests (each test starts its own simulator, each web test gets its own database)
pytest
```

Without PostgreSQL the web tests are skipped, with a note in the report (in CI they fail instead).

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

## The access management system (saved users)

The web backend saves users (name, role, PIN) in PostgreSQL and keeps their PINs in the door: it
reads the door's PIN slots every second and writes back whatever differs. So after a door restart
(PINs live in RAM) the saved PINs come back by themselves.

```bash
cp .env.example .env                 # then choose your own first admin and password in .env
docker compose up --build            # PostgreSQL, the simulator as the door, and the backend
```

Then open http://localhost:8000/docs: the API, to try in the browser. Log in with `POST /api/login`,
then copy the `csrf_token` from its answer into **Authorize** (`X-CSRF-Token`): every change needs it.
The web pages come in the next steps.

Who may do what:
- **Admins** add, change and remove users, give them PINs and logins, and see the door sync.
- **Standard users** log in to change their own PIN and password (`PATCH /api/me`), nothing else.
- At least one admin must be able to log in: the last one can't be removed, demoted or lose the login.
- The first admin comes from `.env` (`DOOR_WEB_FIRST_ADMIN`, `DOOR_WEB_FIRST_PASSWORD`), and only
  while no admin can log in. `.env` is never committed.
- A login lasts 12 hours. A new password, or a removed login, logs the user out everywhere.

- A user with a PIN gets one of the door's 8 PIN slots; a user without a PIN gets none.
- Two users can't share a name or a PIN. A PIN is 4 digits ("0042" too), and the API never shows it again.
- Another door: set `DOOR_TARGET` on the backend in `compose.yaml`, e.g. `rfc2217://host.docker.internal:4000`
  for Wokwi on this PC.
- `docker compose down` stops everything; the users stay in the `db-data` volume.
- The database is updated by migrations (`python/door_web/migrations`) at every start; its data stays.

## Run the tests against another device

```bash
DOOR_TARGET=192.168.1.50:502 pytest   # PowerShell: $env:DOOR_TARGET="..."; pytest
```

## Test counts

- C++ unit tests: 29 (`pio test -e native`)
- Python system tests: 27 (`pytest`), including 3 Hypothesis property tests
