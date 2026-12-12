#include "DoorModbusMap.h"

#include "RegisterMap.h"

namespace door {

using modbus::ExceptionCode;
using namespace reg;

ExceptionCode DoorModbusMap::readCoil(uint16_t addr, bool& out) {
  if (addr == CO_REMOTE_UNLOCK) {
    out = false;  // command coil: always reads 0
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeCoil(uint16_t addr, bool value) {
  if (addr != CO_REMOTE_UNLOCK) return ExceptionCode::IllegalDataAddress;
  if (value) c_.remoteUnlock(nowMs_);
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readDiscreteInput(uint16_t addr, bool& out) {
  switch (addr) {
    case DI_LOCK_ENGAGED: out = c_.lockEngaged(); break;
    case DI_DOOR_OPEN:    out = c_.doorOpen(); break;
    case DI_LOCKED_OUT:   out = c_.state() == State::LockedOut; break;
    case DI_LED_GREEN:    out = c_.greenLed(); break;
    case DI_LED_RED:      out = c_.redLed(); break;
    default: return ExceptionCode::IllegalDataAddress;
  }
  return ExceptionCode::None;
}

ExceptionCode DoorModbusMap::readInput(uint16_t addr, uint16_t& out) {
  switch (addr) {
    case IR_FW_VERSION:      out = kFirmwareVersion; return ExceptionCode::None;
    case IR_STATE:           out = static_cast<uint16_t>(c_.state()); return ExceptionCode::None;
    case IR_FAILED_ATTEMPTS: out = c_.failedAttempts(); return ExceptionCode::None;
    case IR_EVENT_SEQ:       out = c_.eventSeq(); return ExceptionCode::None;
    case IR_UPTIME_S:        out = static_cast<uint16_t>(nowMs_ / 1000u); return ExceptionCode::None;
    default: break;
  }

  const uint16_t eventEnd = IR_EVENT_BASE + kEventWindow * IR_EVENT_REGS_PER_SLOT;
  if (addr >= IR_EVENT_BASE && addr < eventEnd) {
    const uint16_t offset = addr - IR_EVENT_BASE;
    const Event e = c_.eventSlot(static_cast<uint8_t>(offset / IR_EVENT_REGS_PER_SLOT));
    switch (offset % IR_EVENT_REGS_PER_SLOT) {
      case 0: out = e.seq; break;
      case 1: out = static_cast<uint16_t>(e.code); break;
      default: out = e.data; break;
    }
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::readHolding(uint16_t addr, uint16_t& out) {
  if (addr < HR_CONFIG_BASE + kConfigFieldCount) {
    out = c_.config(static_cast<ConfigField>(addr - HR_CONFIG_BASE));
    return ExceptionCode::None;
  }
  if (addr >= HR_PIN_BASE && addr < HR_PIN_BASE + kMaxUsers) {
    out = c_.pin(static_cast<uint8_t>(addr - HR_PIN_BASE));
    return ExceptionCode::None;
  }
  if (simHooks_ && addr == HR_SIM_KEYPAD) {
    out = 0;
    return ExceptionCode::None;
  }
  if (simHooks_ && addr == HR_SIM_DOOR_SENSOR) {
    out = c_.doorOpen() ? 1 : 0;
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

ExceptionCode DoorModbusMap::writeHolding(uint16_t addr, uint16_t value) {
  if (addr < HR_CONFIG_BASE + kConfigFieldCount) {
    return c_.setConfig(static_cast<ConfigField>(addr - HR_CONFIG_BASE), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (addr >= HR_PIN_BASE && addr < HR_PIN_BASE + kMaxUsers) {
    return c_.setPin(static_cast<uint8_t>(addr - HR_PIN_BASE), value, nowMs_)
               ? ExceptionCode::None
               : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && addr == HR_SIM_KEYPAD) {
    if (value > 0x7F) return ExceptionCode::IllegalDataValue;
    return c_.keypad(static_cast<char>(value), nowMs_) ? ExceptionCode::None
                                                       : ExceptionCode::IllegalDataValue;
  }
  if (simHooks_ && addr == HR_SIM_DOOR_SENSOR) {
    if (value > 1) return ExceptionCode::IllegalDataValue;
    c_.setDoorOpen(value == 1, nowMs_);
    return ExceptionCode::None;
  }
  return ExceptionCode::IllegalDataAddress;
}

}  // namespace door
