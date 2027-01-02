#include "DoorController.h"

namespace door {

namespace {

struct Range {
  uint16_t min;
  uint16_t max;
  uint16_t defaultValue;
};

// Allowed range and default for each ConfigField, in enum order.
const Range kConfigRanges[kConfigFieldCount] = {
    {1, 255, 5},    // UnlockTimeS
    {1, 10, 3},     // LockoutThreshold
    {1, 3600, 30},  // LockoutTimeS
    {1, 3600, 10},  // HeldOpenTimeS
};

uint32_t seconds(uint16_t count) { return static_cast<uint32_t>(count) * 1000u; }

}  // namespace

DoorController::DoorController(uint32_t nowMs) {
  for (uint8_t i = 0; i < kMaxUsers; ++i) pins_[i] = kEmptyPin;
  for (uint8_t i = 0; i < kConfigFieldCount; ++i) config_[i] = kConfigRanges[i].defaultValue;
  for (uint8_t i = 0; i < kEventWindow; ++i) events_[i] = Event{0, EventCode::None, kNoData};
  (void)nowMs;
  log(EventCode::PowerUp, kNoData);
}

// The moment a configured duration (set in seconds, e.g. the unlock time) ends, counted from startMs.
uint32_t DoorController::deadlineAfter(uint32_t startMs, ConfigField field) const {
  return startMs + seconds(config(field));
}

// Replaces every member with a freshly constructed controller's. Complete because the controller
// holds all its state by value (no pointers, nothing outside the object); keep it that way.
void DoorController::reset(uint32_t nowMs) { *this = DoorController(nowMs); }

// Wrap-safe "has the deadline passed?". A uint32 millisecond counter wraps
// after ~49.7 days; comparing the signed difference keeps working across that.
bool DoorController::reached(uint32_t nowMs, uint32_t deadlineMs) {
  return static_cast<int32_t>(nowMs - deadlineMs) >= 0;
}

void DoorController::tick(uint32_t nowMs) {
  // In every state: PINs are checked while Unlocked too, and clearing an empty entry is harmless.
  if (reached(nowMs, keyEnteredAtMs_ + kKeypadTimeoutMs)) {
    clearEntry();
  }
  if (wrongPinBlink_ && reached(nowMs, wrongPinBlinkUntilMs_)) {
    wrongPinBlink_ = false;
  }
  if (state_ == State::Unlocked && reached(nowMs, unlockDeadlineMs_)) {
    state_ = State::Locked;
    log(EventCode::Relocked, kNoData);
  }
  if (state_ == State::LockedOut && reached(nowMs, lockoutDeadlineMs_)) {
    state_ = State::Locked;
    failedAttempts_ = 0;
    log(EventCode::LockoutEnded, kNoData);
  }
  if (doorOpen_ && !heldOpenReported_ &&
      reached(nowMs, deadlineAfter(doorOpenedAtMs_, ConfigField::HeldOpenTimeS))) {
    heldOpenReported_ = true;
    log(EventCode::DoorHeldOpen, kNoData);
  }
}

bool DoorController::keypad(char key, uint32_t nowMs) {
  // Let timers fire first, so the key is handled against the current state.
  tick(nowMs);

  if (key >= '0' && key <= '9') {
    keyEnteredAtMs_ = nowMs;  // the timeout counts from the last digit
    appendDigit(key);
    return true;
  }
  if (key == '*') {
    clearEntry();
    return true;
  }
  if (key == '#') {
    submitEntry(nowMs);
    clearEntry();
    return true;
  }
  return false;
}

void DoorController::submitEntry(uint32_t nowMs) {
  if (state_ == State::LockedOut) {
    log(EventCode::DeniedLockedOut, kNoData);
    return;
  }

  if (entryDigits_ == kPinLength) {
    for (uint8_t slot = 0; slot < kMaxUsers; ++slot) {
      if (pins_[slot] != kEmptyPin && pins_[slot] == entryValue_) {
        failedAttempts_ = 0;
        unlockUntil(deadlineAfter(nowMs, ConfigField::UnlockTimeS));
        log(EventCode::AccessGranted, slot);
        return;
      }
    }
  }

  ++failedAttempts_;
  log(EventCode::AccessDenied, kNoData);
  // Feedback: seen and refused. Not while the door is open: the LED stays green, never red and
  // green together (and no late red after the relock). During a lockout red is solid anyway.
  if (state_ != State::Unlocked) {
    wrongPinBlink_ = true;
    wrongPinBlinkUntilMs_ = nowMs + kWrongPinBlinkMs;
  }
  if (failedAttempts_ >= config(ConfigField::LockoutThreshold)) {
    state_ = State::LockedOut;
    lockoutDeadlineMs_ = deadlineAfter(nowMs, ConfigField::LockoutTimeS);
    log(EventCode::LockoutStarted, kNoData);
  }
}

void DoorController::remoteUnlock(uint32_t nowMs) {
  tick(nowMs);
  // An operator unlock overrides a keypad lockout.
  failedAttempts_ = 0;
  unlockUntil(deadlineAfter(nowMs, ConfigField::UnlockTimeS));
  log(EventCode::RemoteUnlock, kNoData);
}

void DoorController::unlockUntil(uint32_t deadlineMs) {
  state_ = State::Unlocked;
  wrongPinBlink_ = false;  // green now: never red and green together
  unlockDeadlineMs_ = deadlineMs;
}

void DoorController::setDoorOpen(bool open, uint32_t nowMs) {
  tick(nowMs);
  if (open == doorOpen_) return;

  doorOpen_ = open;
  if (open) {
    doorOpenedAtMs_ = nowMs;
    heldOpenReported_ = false;
    log(EventCode::DoorOpened, kNoData);
    forcedOpen_ = lockEngaged();
    if (forcedOpen_) log(EventCode::DoorForcedOpen, kNoData);
  } else {
    forcedOpen_ = false;
    log(EventCode::DoorClosed, kNoData);
  }
}

bool DoorController::setPin(uint8_t slot, uint16_t newPin, uint32_t nowMs) {
  if (slot >= kMaxUsers) return false;
  if (newPin > kMaxPin && newPin != kEmptyPin) return false;
  tick(nowMs);
  pins_[slot] = newPin;
  log(EventCode::ConfigChanged, static_cast<uint16_t>(kPinSlotEventData + slot));
  return true;
}

uint16_t DoorController::pin(uint8_t slot) const {
  return slot < kMaxUsers ? pins_[slot] : kEmptyPin;
}

bool DoorController::setConfig(ConfigField field, uint16_t value, uint32_t nowMs) {
  const uint8_t index = static_cast<uint8_t>(field);
  if (index >= kConfigFieldCount) return false;
  if (value < kConfigRanges[index].min || value > kConfigRanges[index].max) return false;
  tick(nowMs);
  config_[index] = value;
  log(EventCode::ConfigChanged, index);
  return true;
}

uint16_t DoorController::config(ConfigField field) const {
  const uint8_t index = static_cast<uint8_t>(field);
  return index < kConfigFieldCount ? config_[index] : 0;
}

Event DoorController::eventSlot(uint8_t slot) const {
  return slot < kEventWindow ? events_[slot] : Event{0, EventCode::None, kNoData};
}

void DoorController::log(EventCode code, uint16_t data) {
  ++eventSeq_;
  if (eventSeq_ == 0) eventSeq_ = 1;  // 0 means "empty", so skip it on wrap-around
  events_[eventSeq_ % kEventWindow] = Event{eventSeq_, code, data};
}

void DoorController::clearEntry() {
  entryValue_ = 0;
  entryDigits_ = 0;
}

// Adds one typed digit ('0'..'9') to the entry. The entry is kept as a number, because the stored
// PINs are numbers (Modbus registers hold 16-bit values): typing 1, 2, 3, 4 builds 1, 12, 123, 1234.
// Digits beyond kPinLength are only counted, so the entry is later denied as too long.
void DoorController::appendDigit(char key) {
  if (entryDigits_ < 255) ++entryDigits_;
  if (entryDigits_ <= kPinLength) {
    const uint16_t digit = static_cast<uint16_t>(key - '0');  // '7' - '0' = 7 (ASCII codes are in order)
    entryValue_ = static_cast<uint16_t>(entryValue_ * 10 + digit);
  }
}

const char* stateName(State state) {
  switch (state) {
    case State::Locked: return "LOCKED";
    case State::Unlocked: return "UNLOCKED";
    case State::LockedOut: return "LOCKED_OUT";
  }
  return "UNKNOWN";
}

const char* eventName(EventCode code) {
  switch (code) {
    case EventCode::None: return "NONE";
    case EventCode::PowerUp: return "POWER_UP";
    case EventCode::AccessGranted: return "ACCESS_GRANTED";
    case EventCode::AccessDenied: return "ACCESS_DENIED";
    case EventCode::LockoutStarted: return "LOCKOUT_STARTED";
    case EventCode::LockoutEnded: return "LOCKOUT_ENDED";
    case EventCode::DeniedLockedOut: return "DENIED_LOCKED_OUT";
    case EventCode::RemoteUnlock: return "REMOTE_UNLOCK";
    case EventCode::Relocked: return "RELOCKED";
    case EventCode::DoorOpened: return "DOOR_OPENED";
    case EventCode::DoorClosed: return "DOOR_CLOSED";
    case EventCode::DoorForcedOpen: return "DOOR_FORCED_OPEN";
    case EventCode::DoorHeldOpen: return "DOOR_HELD_OPEN";
    case EventCode::ConfigChanged: return "CONFIG_CHANGED";
  }
  return "UNKNOWN";
}

}  // namespace door
