#include "DoorModbusMap.h"

#include "RegisterMap.h"

namespace door {

using modbus::ExceptionCode;
using namespace reg;

namespace {

// Register address -> what it stands for. Callers check that the address is in the range first.
uint8_t pinSlotOf(uint16_t address) { return static_cast<uint8_t>(address - HOLDING_REG_PIN_BASE); }
ConfigField configFieldOf(uint16_t address) { return static_cast<ConfigField>(address - HOLDING_REG_CONFIG_BASE); }

}  // namespace

ExceptionCode DoorModbusMap::readCoil(uint16_t address, bool& out) {
  if (address == COIL_REMOTE_UNLOCK) {
    out = false;  // command coil: always reads 0
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeCoil(uint16_t address, bool value) {
  if (address != COIL_REMOTE_UNLOCK) return ExceptionCode::IllegalDataAddress;
  if (value) controller_.remoteUnlock(nowMs_);
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readDiscreteInput(uint16_t address, bool& out) {
  switch (address) {
    case DISCRETE_INPUT_LOCK_ENGAGED: out = controller_.lockEngaged(); break;
    case DISCRETE_INPUT_DOOR_OPEN:    out = controller_.doorOpen(); break;
    case DISCRETE_INPUT_LOCKED_OUT:   out = controller_.state() == State::LockedOut; break;
    case DISCRETE_INPUT_LED_GREEN:    out = controller_.greenLed(); break;
    case DISCRETE_INPUT_LED_RED:      out = controller_.redLed(); break;
    default: return ExceptionCode::IllegalDataAddress;
  }
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readInput(uint16_t address, uint16_t& out) {
  switch (address) {
    case INPUT_REG_FW_VERSION:      out = kFirmwareVersion; return ExceptionCode::None;
    case INPUT_REG_STATE:           out = static_cast<uint16_t>(controller_.state()); return ExceptionCode::None;
    case INPUT_REG_FAILED_ATTEMPTS: out = controller_.failedAttempts(); return ExceptionCode::None;
    case INPUT_REG_EVENT_SEQ:       out = controller_.eventSeq(); return ExceptionCode::None;
    case INPUT_REG_UPTIME_S:        out = static_cast<uint16_t>(nowMs_ / 1000u); return ExceptionCode::None;
    default: break;
  }

  const uint16_t eventEnd = INPUT_REG_EVENT_BASE + kEventWindow * INPUT_REG_EVENT_REGS_PER_SLOT;
  if (address >= INPUT_REG_EVENT_BASE && address < eventEnd) {
    const uint16_t offset = address - INPUT_REG_EVENT_BASE;
    const Event event = controller_.eventSlot(static_cast<uint8_t>(offset / INPUT_REG_EVENT_REGS_PER_SLOT));
    switch (offset % INPUT_REG_EVENT_REGS_PER_SLOT) {
      case 0: out = event.seq; break;
      case 1: out = static_cast<uint16_t>(event.code); break;
      default: out = event.data; break;
    }
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::readHolding(uint16_t address, uint16_t& out) {
  if (address < HOLDING_REG_CONFIG_BASE + kConfigFieldCount) {
    out = controller_.config(configFieldOf(address));
    return ExceptionCode::None;
  }
  if (address >= HOLDING_REG_PIN_BASE && address < HOLDING_REG_PIN_BASE + kMaxUsers) {
    out = controller_.pin(pinSlotOf(address));
    return ExceptionCode::None;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_KEYPAD) {
    out = 0;
    return ExceptionCode::None;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_DOOR_SENSOR) {
    out = controller_.doorOpen() ? 1 : 0;
    return ExceptionCode::None;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_FACTORY_RESET) {
    out = 0;
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeHolding(uint16_t address, uint16_t value) {
  if (address < HOLDING_REG_CONFIG_BASE + kConfigFieldCount) {
    return controller_.setConfig(configFieldOf(address), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (address >= HOLDING_REG_PIN_BASE && address < HOLDING_REG_PIN_BASE + kMaxUsers) {
    return controller_.setPin(pinSlotOf(address), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_KEYPAD) {
    if (value > 0x7F) return ExceptionCode::IllegalDataValue;
    return controller_.keypad(static_cast<char>(value), nowMs_) ? ExceptionCode::None
                                                       : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_DOOR_SENSOR) {
    if (value > 1) return ExceptionCode::IllegalDataValue;
    controller_.setDoorOpen(value == 1, nowMs_);
    return ExceptionCode::None;
  }
  if (simHooks_ && address == HOLDING_REG_SIM_FACTORY_RESET) {
    if (value != 1) return ExceptionCode::IllegalDataValue;
    // A brand-new controller, exactly as at power-on: the tests' "fresh device" on a target that
    // keeps running between tests (Wokwi). The firmware keeps everything in RAM, so this is complete.
    controller_ = DoorController(nowMs_);
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

}  // namespace door
