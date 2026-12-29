// Transport-independent Modbus PDU handling.
//
// A Modbus message has two layers:
//   - the PDU (Protocol Data Unit): function code + data. Same everywhere.
//   - the transport framing around it: MBAP header for Modbus TCP,
//     slave address + CRC for Modbus RTU over serial.
//
// This file only handles the PDU. The simulator wraps it in TCP framing (Stage A);
// ModbusRtu.h wraps the very same code in RTU framing for serial lines (Wokwi, the Arduino).
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace modbus {

enum class ExceptionCode : uint8_t {
  None = 0,
  IllegalFunction = 1,
  IllegalDataAddress = 2,
  IllegalDataValue = 3,
  ServerDeviceFailure = 4,
};

enum FunctionCode : uint8_t {
  ReadCoils = 0x01,
  ReadDiscreteInputs = 0x02,
  ReadHoldingRegisters = 0x03,
  ReadInputRegisters = 0x04,
  WriteSingleCoil = 0x05,
  WriteSingleRegister = 0x06,
  WriteMultipleRegisters = 0x10,
};

// The device implements this interface; the PDU handler calls it per address.
class DataModel {
 public:
  virtual ~DataModel() {}
  virtual ExceptionCode readCoil(uint16_t address, bool& out) = 0;
  virtual ExceptionCode readDiscreteInput(uint16_t address, bool& out) = 0;
  virtual ExceptionCode readHolding(uint16_t address, uint16_t& out) = 0;
  virtual ExceptionCode readInput(uint16_t address, uint16_t& out) = 0;
  virtual ExceptionCode writeCoil(uint16_t address, bool value) = 0;
  virtual ExceptionCode writeHolding(uint16_t address, uint16_t value) = 0;
};

constexpr size_t kMaxPduSize = 253;

// Processes one request PDU and writes the response PDU into `response`
// (which must hold at least kMaxPduSize bytes).
// Returns the response length in bytes (normal or exception response).
size_t processPdu(DataModel& model, const uint8_t* request, size_t reqLen, uint8_t* response);

}  // namespace modbus
