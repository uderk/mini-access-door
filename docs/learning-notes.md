# Learning notes

What this project teaches, design questions it raises, and exercises.
Links to the learning plan: `D:\AIDiscussion\learning-plan.md`.

## 1. Test oracles used in this project (Lesson 1.1)

| Oracle type | Where |
|---|---|
| **Specified** | Most unit tests and `test_access.py`: "PIN 1234 in slot 3 → ACCESS_GRANTED with data 3" |
| **Implicit** | `test_event_sequence_has_no_gaps`: whatever happens, event numbers increase by exactly 1. Also: the simulator must never crash or close the connection on a valid request. |
| **Metamorphic** | `test_properties.py`: revoke + re-grant = never revoked; adding a user never removes access |
| **Derived** | Coming in Stage B/C: the same Python suite against Wokwi and the real Mega. The simulator becomes the reference. |

## 2. Architecture: why it is split this way

```
firmware/lib/door_core/        pure logic, no hardware, no OS, no STL
  DoorController               the device behaviour (state machine, PINs, events)
  ModbusPdu                    Modbus function codes, independent of TCP/RTU
  DoorModbusMap                register number <-> controller method
firmware/src/sim/sim_main.cpp  "adapter" for the PC: sockets, real clock, console
(Stage C) src/mega/            "adapter" for the Mega: keypad, LCD, servo, serial
```

This is the **ports and adapters** pattern. The logic is tested once, quickly, with a fake clock. The adapters stay thin, so there is little that can differ between simulation and reality. The differences that remain are exactly what Stage C measures.

## 3. Design questions found while building (good discussion material)

1. **Partial writes.** Function code 16 writes registers one by one. If the 3rd of 5 values is invalid, the first 2 are already written. The Modbus spec does not forbid this. Should the device validate everything first? There is a test that documents today's behaviour: `test_write_multiple_is_not_atomic`.
2. **PINs are readable over Modbus.** Anyone on the network can read registers 10–17. Modbus has no authentication at all. → Phase 3 (security): threat-model this device with STRIDE.
3. **Remote unlock ends a lockout.** Is that right? An operator override is realistic, but it is a policy decision that should be written down.
4. **The event window holds only 8 events.** If the master polls too slowly, events are lost. The simulator console prints a warning when that happens. How would you detect it from the master side? (Hint: gaps in `seq`.)
5. **16-bit sequence numbers wrap** after 65 535 events and continue at 1 (0 means "empty slot"). Solved: comparing them with `<` or `>` breaks at the wrap, so `client.py` counts the distance across the wrap instead, and `events(since=...)`, the newest event and the lost-event count all use it. `test_client_events.py` covers the wrap. Question to think about: how far apart can two sequence numbers be before "newer" becomes ambiguous?
6. **No fresh device outside the simulator.** On the simulator, the `door` fixture starts a new process for every test, so each test starts in factory state. On Wokwi or the real Mega (`DOOR_TARGET=host:port`) it connects to a device that is already running and resets nothing: every test inherits the previous test's PINs, config, state and event log. Before Stage C the fixture needs a "reset to factory state" step for those targets (a reset command? a power cycle? restoring every register?), or the tests stop being independent there.

7. **Stage B finding: the RTU frame silence is too short for Wokwi.** Modbus RTU ends a frame after 3.5 characters of silence (about 3.6 ms at 9600 baud; the firmware uses 4 ms). Against the Mega firmware in Wokwi, requests got no answer, longer requests more often (a 25-byte write failed 10 of 40 times, a 53-byte *reply* never): over RFC2217 the bytes of one request arrive with pauses (measured up to 53 ms), a pause cut the frame, the CRC failed, the device stayed silent, and the 2 s retry broke the time-sensitive tests. A 20 ms silence helped but wasn't enough. **The fix:** most requests say their own length (function codes 1-6: 8 bytes; 15 and 16: 9 + the byte count), so the device now serves a request as soon as it is complete (`rtuRequestLength`), and only frames of unknown length end at the silence. Proven on Wokwi: a request with a 300 ms pause in the middle is answered. **What is left:** about 0.5-1 % of requests still arrive damaged or incomplete, at random and more often the longer they are; a probe showed the device never executed them (293 writes answered, 293 executed, 7 lost), and no byte value is to blame. The likely cause is inside Wokwi (the simulated Mega running slower than real time, so incoming bytes overwrite each other), unproven from the outside. **Also:** a hidden Wokwi tab pauses the simulation; the tests then fail with "no response" for minutes. Questions for Stage C: what does the real board's USB-serial chip do to the gaps between bytes, and does the random loss exist on real hardware at all?

## 4. Exercises

**Exercise A1: find the missing timeout (bug hunt).**
Someone types `12` on the keypad and walks away. The next person types their correct PIN `1234#`. What happens, and why? Write a failing test first (C++ or Python), then decide how the device should behave and fix it.

*Solved in PR #20.* What happened: the leftover digits were joined to the next person's keys. `12` + `34#` **opened the door** (a security bug), and the right `1234#` after `123` was denied. Decisions: the entry is thrown away 5 s after the **last digit** (`kKeypadTimeoutMs`), at exactly 5 s, in **every** state (PINs are also checked while the door is unlocked), and an abandoned entry is **not** a failed attempt. The tests came first and made CI red with exactly the predicted failures; the fix turned it green without changing them. Two guard tests (a slow typist, 1 ms before the timeout) stop a fix that clears too eagerly. The AI review found the one gap the tests missed: the first fix only worked while the door was locked.

**Exercise A2: one more metamorphic relation.**
Write a Hypothesis test for: "the order in which PINs are enrolled does not change who gets access."

**Exercise A3: read the protocol.**
Run the simulator and the CLI, and capture the traffic with Wireshark (filter `tcp.port == 5020`, decode as Modbus/TCP). Find the MBAP header, function code and exception response in a failed request.

**Exercise A4: predictions for Stage C (write them down now!).**
Before you have the real hardware, write down where you expect the simulation to differ from reality. For example: key bounce, the servo needing time to move, serial timing at 9600 baud, the Mega resetting when the servo draws current. In Stage C, compare your predictions with what you measure.

## 5. Test infrastructure plan

The same Python tests run against every target; only `DOOR_TARGET` changes. How each target gets a fresh device, and how runs get faster, grows in layers:

1. **Now: parallel runs on one machine.** `pytest-xdist` runs 4 tests at a time (`-n 4` in `pytest.ini`). Every test starts its own simulator on its own port, so they don't collide. Against a running device (`DOOR_TARGET`) `conftest.py` switches to one test at a time: it is one door. Measured: the suite went from about 20 s to about 8 s; the floor is the longest test (the 6 s keypad-timeout wait). More workers were slower (start-up cost).
2. **Stage B (Wokwi): a container per target.** A `sim` image and a `wokwi` image (with `wokwi-cli`), so the setup is the same on any PC and in CI.
3. **Later: a CI matrix.** Targets × firmware versions (run today's tests against older firmware), and splitting the suite across CI jobs when it grows.
4. **Stage C (real Mega): no container at first.** Run pytest directly on Windows against the COM port: fewer layers between the tests and the board, and one board means one run at a time anyway. Optional later: a Linux self-hosted CI runner with the board passed into a container (`--device /dev/ttyACM0`). On Windows with Docker Desktop that needs `usbipd-win` (`usbipd bind`, then `usbipd attach --wsl` after each replug).

**A fresh device per test (design question 6)**, decided per target; the fixture hides the difference, the tests don't change:
- Simulator: a new simulator process per test (as today).
- Wokwi: a factory-reset **test hook** register, like the keypad and door-sensor hooks (answers "illegal address" on real hardware). Chosen because the Wokwi docs don't document a way for a test to restart the virtual board: no reset command in `wokwi-cli`, no DTR reset, and the RFC2217 serial forwarding of the VS Code extension is only shown for ESP32. A new cloud simulation per test (`wokwi-cli`) would use up the free 50 simulation minutes per 30 days quickly.
- Real Mega: a reboot over the serial line (DTR), which resets an Arduino. The firmware keeps everything in RAM, so a reboot is a full factory reset.
