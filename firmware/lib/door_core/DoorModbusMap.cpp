#include "DoorModbusMap.h"

#include "RegisterMap.h"

namespace door {

using modbus::ExceptionCode;
using namespace reg;

ExceptionCode DoorModbusMap::readCoil(uint16_t addr, bool& out) {
  if (addr == COIL_REMOTE_UNLOCK) {
    out = false;  // command coil: always reads 0
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeCoil(uint16_t addr, bool value) {
  if (addr != COIL_REMOTE_UNLOCK) return ExceptionCode::IllegalDataAddress;
  if (value) c_.remoteUnlock(nowMs_);
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readDiscreteInput(uint16_t addr, bool& out) {
  switch (addr) {
    case DISCRETE_INPUT_LOCK_ENGAGED: out = c_.lockEngaged(); break;
    case DISCRETE_INPUT_DOOR_OPEN:    out = c_.doorOpen(); break;
    case DISCRETE_INPUT_LOCKED_OUT:   out = c_.state() == State::LockedOut; break;
    case DISCRETE_INPUT_LED_GREEN:    out = c_.greenLed(); break;
    case DISCRETE_INPUT_LED_RED:      out = c_.redLed(); break;
    default: return ExceptionCode::IllegalDataAddress;
  }
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readInput(uint16_t addr, uint16_t& out) {
  switch (addr) {
    case INPUT_REG_FW_VERSION:      out = kFirmwareVersion; return ExceptionCode::None;
    case INPUT_REG_STATE:           out = static_cast<uint16_t>(c_.state()); return ExceptionCode::None;
    case INPUT_REG_FAILED_ATTEMPTS: out = c_.failedAttempts(); return ExceptionCode::None;
    case INPUT_REG_EVENT_SEQ:       out = c_.eventSeq(); return ExceptionCode::None;
    case INPUT_REG_UPTIME_S:        out = static_cast<uint16_t>(nowMs_ / 1000u); return ExceptionCode::None;
    default: break;
  }

  const uint16_t eventEnd = INPUT_REG_EVENT_BASE + kEventWindow * INPUT_REG_EVENT_REGS_PER_SLOT;
  if (addr >= INPUT_REG_EVENT_BASE && addr < eventEnd) {
    const uint16_t offset = addr - INPUT_REG_EVENT_BASE;
    const Event e = c_.eventSlot(static_cast<uint8_t>(offset / INPUT_REG_EVENT_REGS_PER_SLOT));
    switch (offset % INPUT_REG_EVENT_REGS_PER_SLOT) {
      case 0: out = e.seq; break;
      case 1: out = static_cast<uint16_t>(e.code); break;
      default: out = e.data; break;
    }
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::readHolding(uint16_t addr, uint16_t& out) {
  if (addr < HOLDING_REG_CONFIG_BASE + kConfigFieldCount) {
    out = c_.config(static_cast<ConfigField>(addr - HOLDING_REG_CONFIG_BASE));
    return ExceptionCode::None;
  }
  if (addr >= HOLDING_REG_PIN_BASE && addr < HOLDING_REG_PIN_BASE + kMaxUsers) {
    out = c_.pin(static_cast<uint8_t>(addr - HOLDING_REG_PIN_BASE));
    return ExceptionCode::None;
  }
  if (simHooks_ && addr == HOLDING_REG_SIM_KEYPAD) {
    out = 0;
    return ExceptionCode::None;
  }
  if (simHooks_ && addr == HOLDING_REG_SIM_DOOR_SENSOR) {
    out = c_.doorOpen() ? 1 : 0;
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeHolding(uint16_t addr, uint16_t value) {
  if (addr < HOLDING_REG_CONFIG_BASE + kConfigFieldCount) {
    return c_.setConfig(static_cast<ConfigField>(addr - HOLDING_REG_CONFIG_BASE), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (addr >= HOLDING_REG_PIN_BASE && addr < HOLDING_REG_PIN_BASE + kMaxUsers) {
    return c_.setPin(static_cast<uint8_t>(addr - HOLDING_REG_PIN_BASE), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && addr == HOLDING_REG_SIM_KEYPAD) {
    if (value > 0x7F) return ExceptionCode::IllegalDataValue;
    return c_.keypad(static_cast<char>(value), nowMs_) ? ExceptionCode::None
                                                       : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && addr == HOLDING_REG_SIM_DOOR_SENSOR) {
    if (value > 1) return ExceptionCode::IllegalDataValue;
    c_.setDoorOpen(value == 1, nowMs_);
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

}  // namespace door
