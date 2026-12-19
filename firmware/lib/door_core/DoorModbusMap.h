// Connects the Modbus register map to the DoorController.
// This is the only place that knows both "register 10" and "PIN slot 0".
#pragma once

#include "DoorController.h"
#include "ModbusPdu.h"

namespace door {

class DoorModbusMap : public modbus::DataModel {
 public:
  // simHooks: expose the simulation-only registers (keypad and door sensor
  // injection). On real hardware these inputs come from physical devices.
  DoorModbusMap(DoorController& controller, bool simHooks)
      : controller_(controller), simHooks_(simHooks) {}

  // The transport sets the current time before each request.
  void setNow(uint32_t nowMs) { nowMs_ = nowMs; }

  modbus::ExceptionCode readCoil(uint16_t address, bool& out) override;
  modbus::ExceptionCode readDiscreteInput(uint16_t address, bool& out) override;
  modbus::ExceptionCode readHolding(uint16_t address, uint16_t& out) override;
  modbus::ExceptionCode readInput(uint16_t address, uint16_t& out) override;
  modbus::ExceptionCode writeCoil(uint16_t address, bool value) override;
  modbus::ExceptionCode writeHolding(uint16_t address, uint16_t value) override;

 private:
  DoorController& controller_;
  bool simHooks_;
  uint32_t nowMs_ = 0;
};

}  // namespace door
