// DoorController: the device logic of the mini access door.
//
// This file knows NOTHING about hardware, sockets or Modbus. Inputs come in as
// method calls (a key was pressed, the door sensor changed, time passed) and
// outputs are read back as state (is the lock engaged, which LED is on).
//
// Time is passed in as `nowMs` instead of being read from a clock. That makes
// the logic fully deterministic and easy to unit-test with a fake clock.
//
// Written for C++11 without the standard library (no <vector>, no <string>),
// so the same code compiles for the Arduino Mega (AVR) in Stage B and C.
#pragma once

#include <stdint.h>

namespace door {

enum class State : uint8_t {
  Locked = 0,
  Unlocked = 1,
  LockedOut = 2,  // too many wrong PINs; keypad blocked for a while
};

enum class EventCode : uint16_t {
  None = 0,
  PowerUp = 1,
  AccessGranted = 2,    // data = user slot
  AccessDenied = 3,     // wrong or malformed PIN
  LockoutStarted = 4,
  LockoutEnded = 5,     // lockout time expired; keypad accepts PINs again
  DeniedLockedOut = 6,  // PIN entered during lockout
  RemoteUnlock = 7,
  Relocked = 8,
  DoorOpened = 9,
  DoorClosed = 10,
  DoorForcedOpen = 11,  // door opened while the lock was engaged
  DoorHeldOpen = 12,    // door open longer than heldOpenTimeS
  ConfigChanged = 13,   // data = ConfigField, or kPinSlotEventData + PIN slot
};

enum class ConfigField : uint8_t {
  UnlockTimeS = 0,
  LockoutThreshold = 1,
  LockoutTimeS = 2,
  HeldOpenTimeS = 3,
};
constexpr uint8_t kConfigFieldCount = 4;

constexpr uint16_t kNoData = 0xFFFF;
constexpr uint16_t kEmptyPin = 0xFFFF;
constexpr uint8_t kMaxUsers = 8;
constexpr uint8_t kEventWindow = 8;  // how many recent events are kept
constexpr uint8_t kPinLength = 4;
constexpr uint16_t kMaxPin = 9999;  // the largest PIN with kPinLength digits
constexpr uint32_t kKeypadTimeoutMs = 5000;  // a half-typed PIN is discarded after this long without a digit
constexpr uint32_t kWrongPinBlinkMs = 1000;  // the red LED blinks this long after a wrong PIN
// CONFIG_CHANGED event data: 0..kConfigFieldCount-1 = the config field, kPinSlotEventData + s = PIN slot s.
constexpr uint16_t kPinSlotEventData = 0x100;

struct Event {
  uint16_t seq;  // 0 = empty slot; otherwise increases by 1 per event
  EventCode code;
  uint16_t data;
};

class DoorController {
 public:
  explicit DoorController(uint32_t nowMs);

  // ---- Inputs -------------------------------------------------------------
  // Keys: '0'-'9' enter digits, '#' submits, '*' clears. Returns false for any
  // other character.
  bool keypad(char key, uint32_t nowMs);
  void setDoorOpen(bool open, uint32_t nowMs);
  void remoteUnlock(uint32_t nowMs);
  // Call regularly so timers (relock, lockout end, held open) can fire.
  void tick(uint32_t nowMs);

  // ---- Configuration ------------------------------------------------------
  // Both return false if the value is out of range; nothing changes then.
  bool setPin(uint8_t slot, uint16_t newPin, uint32_t nowMs);  // 0..kMaxPin or kEmptyPin
  bool setConfig(ConfigField field, uint16_t value, uint32_t nowMs);
  uint16_t pin(uint8_t slot) const;
  uint16_t config(ConfigField field) const;

  // ---- Outputs ------------------------------------------------------------
  State state() const { return state_; }
  bool lockEngaged() const { return state_ != State::Unlocked; }
  bool doorOpen() const { return doorOpen_; }
  // Alarms, active until the door closes: opened while locked (forced), or open too long (held).
  bool forcedOpen() const { return forcedOpen_; }
  bool heldOpen() const { return doorOpen_ && heldOpenReported_; }
  bool greenLed() const { return state_ == State::Unlocked; }
  // Red: solid during a lockout, and a short blink after a wrong PIN (feedback at the keypad).
  bool redLed() const { return state_ == State::LockedOut || wrongPinBlink_; }
  uint16_t failedAttempts() const { return failedAttempts_; }

  // ---- Event log ----------------------------------------------------------
  uint16_t eventSeq() const { return eventSeq_; }  // seq of the newest event
  // Back to the state right after construction: factory settings, no PINs, a fresh event log.
  // Used by the factory-reset test hook.
  void reset(uint32_t nowMs);

  // The event with sequence number s is stored in slot (s % kEventWindow).
  Event eventSlot(uint8_t slot) const;

 private:
  void submitEntry(uint32_t nowMs);
  void unlockUntil(uint32_t deadlineMs);
  void log(EventCode code, uint16_t data);
  void clearEntry();
  void appendDigit(char key);
  uint32_t deadlineAfter(uint32_t startMs, ConfigField field) const;
  static bool reached(uint32_t nowMs, uint32_t deadlineMs);

  State state_ = State::Locked;
  bool doorOpen_ = false;
  bool heldOpenReported_ = false;
  bool forcedOpen_ = false;  // opened while locked, and not closed since
  uint32_t unlockDeadlineMs_ = 0;
  uint32_t lockoutDeadlineMs_ = 0;
  uint32_t doorOpenedAtMs_ = 0;
  uint16_t failedAttempts_ = 0;

  // Keypad entry buffer
  uint16_t entryValue_ = 0;
  uint8_t entryDigits_ = 0;
  uint32_t keyEnteredAtMs_ = 0;  // time of the last digit pressed; the entry timeout counts from here

  // The red blink after a wrong PIN
  bool wrongPinBlink_ = false;
  uint32_t wrongPinBlinkUntilMs_ = 0;

  uint16_t pins_[kMaxUsers];
  uint16_t config_[kConfigFieldCount];

  Event events_[kEventWindow];
  uint16_t eventSeq_ = 0;
};

// Names of states and event codes, as in the Python enums (registers.py); event names also match
// docs/register-map.md. test_register_map_sync.py checks them against registers.py.
// Used by the simulator console and by the C++ tests, so a failure reads
// "Expected 'ACCESS_GRANTED' Was 'ACCESS_DENIED'" instead of "Expected 2 Was 3".
const char* stateName(State state);
const char* eventName(EventCode code);

}  // namespace door
