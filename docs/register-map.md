# Register map

Modbus unit ID: any (the simulator answers every unit ID).
Source of truth in code: `firmware/lib/door_core/RegisterMap.h`. Python mirror: `python/door_master/registers.py`.

Addresses not listed below return exception **02 (illegal data address)**.
Values out of range return exception **03 (illegal data value)**.

## Discrete inputs (function code 02, read-only)

| Addr | Name | Meaning |
|---|---|---|
| 0 | LOCK_ENGAGED | 1 = locked (state Locked or LockedOut) |
| 1 | DOOR_OPEN | 1 = door sensor reports open |
| 2 | LOCKED_OUT | 1 = keypad blocked after too many wrong PINs |
| 3 | LED_GREEN | on while unlocked |
| 4 | LED_RED | on while locked out; a 1 s blink after a wrong PIN |

## Coils (function code 01 to read, 05 to write)

| Addr | Name | Meaning |
|---|---|---|
| 0 | REMOTE_UNLOCK | write 1 = unlock for `unlock_time_s`; also ends a lockout. Always reads 0. |

## Input registers (function code 04, read-only)

| Addr | Name | Meaning |
|---|---|---|
| 0 | FW_VERSION | 0x0100 = 1.0 |
| 1 | STATE | 0 Locked, 1 Unlocked, 2 LockedOut |
| 2 | FAILED_ATTEMPTS | wrong PINs since the last success or lockout end |
| 3 | EVENT_SEQ | sequence number of the newest event |
| 4 | UPTIME_S | seconds since start (wraps after ~18 h) |
| 10–33 | EVENT_WINDOW | 8 slots × 3 registers: `seq, code, data`. Event *n* is in slot *n mod 8*. `seq = 0` means empty. |

### Event codes

| Code | Name | data |
|---|---|---|
| 1 | POWER_UP | – |
| 2 | ACCESS_GRANTED | user slot 0–7 |
| 3 | ACCESS_DENIED | – |
| 4 | LOCKOUT_STARTED | – |
| 5 | LOCKOUT_ENDED | – |
| 6 | DENIED_LOCKED_OUT | – |
| 7 | REMOTE_UNLOCK | – |
| 8 | RELOCKED | – |
| 9 | DOOR_OPENED | – |
| 10 | DOOR_CLOSED | – |
| 11 | DOOR_FORCED_OPEN | – (door opened while locked) |
| 12 | DOOR_HELD_OPEN | – (open longer than `held_open_time_s`) |
| 13 | CONFIG_CHANGED | 0–3 = config register, 0x100 + slot = PIN slot |

"–" means data = 0xFFFF.

## Holding registers (function code 03 to read, 06 / 16 to write)

| Addr | Name | Range | Default |
|---|---|---|---|
| 0 | UNLOCK_TIME_S | 1–255 | 5 |
| 1 | LOCKOUT_THRESHOLD | 1–10 | 3 |
| 2 | LOCKOUT_TIME_S | 1–3600 | 30 |
| 3 | HELD_OPEN_TIME_S | 1–3600 | 10 |
| 10–17 | PIN slot 0–7 | 0–9999, 0xFFFF = empty | empty |
| 100 | SIM_KEYPAD | write an ASCII key: `0`–`9`, `*`, `#`. Reads 0. | simulator only |
| 101 | SIM_DOOR_SENSOR | 0 closed, 1 open | simulator only |
| 102 | SIM_FACTORY_RESET | write 1: back to the factory state. Reads 0. | simulator only |

PINs are always typed as 4 digits: PIN 42 is entered as `0042#`.

Registers 100–102 are **simulation hooks**: 100–101 replace the physical keypad and door sensor, and 102 puts the device back into its factory state (no PINs, default settings, a fresh event log; the uptime in input register 4 keeps counting), so tests get a fresh device on a target that keeps running between tests (Wokwi). On real hardware (`simHooks = false`) they return exception 02.
