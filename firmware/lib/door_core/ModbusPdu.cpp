// Handles one Modbus request PDU and builds the response PDU (see ModbusPdu.h).
//
// Names are spelled out here. Modbus specifications, other code and tools such as
// Wireshark usually use these abbreviations for the same things:
//   FC        function code (functionCode): what the request does, e.g. 0x03 read holding registers
//   addr      address: the first register or coil the request is about
//   qty       quantity: how many registers or coils, starting at the address
//   req       request: the PDU the master sent
//   resp      response: the PDU this device sends back
//   EC        exception code (exceptionCode): why a request was refused, e.g. 02 illegal data address
//   len       length: number of bytes in a request or response
//   BE / be16 big-endian 16-bit value (readBigEndian16): Modbus sends the high byte first
//   PDU       protocol data unit: function code + data, without the TCP or RTU framing (kept as is)

#include "ModbusPdu.h"

namespace modbus {

namespace {

// Widen to uint16_t before shifting: on AVR an int is 16 bits, and shifting a byte of 0x80 or more
// 8 places as a signed int would be undefined behaviour.
uint16_t readBigEndian16(const uint8_t* bytes) {
  return static_cast<uint16_t>((static_cast<uint16_t>(bytes[0]) << 8) | bytes[1]);
}

void writeBigEndian16(uint8_t* out, uint16_t value) {
  out[0] = static_cast<uint8_t>(value >> 8);
  out[1] = static_cast<uint8_t>(value & 0xFF);
}

size_t exception(uint8_t functionCode, ExceptionCode code, uint8_t* response) {
  response[0] = static_cast<uint8_t>(functionCode | 0x80);
  response[1] = static_cast<uint8_t>(code);
  return 2;
}

// Address range check: address + quantity must not run past 0xFFFF.
bool rangeFits(uint16_t address, uint16_t quantity) { return static_cast<uint32_t>(address) + quantity <= 0x10000u; }

size_t readBits(DataModel& model, uint8_t functionCode, const uint8_t* request, size_t length, uint8_t* response) {
  if (length != 5) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  const uint16_t address = readBigEndian16(request + 1);
  const uint16_t quantity = readBigEndian16(request + 3);
  if (quantity < 1 || quantity > 2000) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  if (!rangeFits(address, quantity)) return exception(functionCode, ExceptionCode::IllegalDataAddress, response);

  const uint8_t byteCount = static_cast<uint8_t>((quantity + 7) / 8);
  response[0] = functionCode;
  response[1] = byteCount;
  for (uint8_t i = 0; i < byteCount; ++i) response[2 + i] = 0;

  for (uint16_t i = 0; i < quantity; ++i) {
    bool bit = false;
    const ExceptionCode exceptionCode = (functionCode == ReadCoils) ? model.readCoil(address + i, bit)
                                               : model.readDiscreteInput(address + i, bit);
    if (exceptionCode != ExceptionCode::None) return exception(functionCode, exceptionCode, response);
    if (bit) response[2 + i / 8] |= static_cast<uint8_t>(1u << (i % 8));
  }
  return 2u + byteCount;
}

size_t readRegisters(DataModel& model, uint8_t functionCode, const uint8_t* request, size_t length, uint8_t* response) {
  if (length != 5) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  const uint16_t address = readBigEndian16(request + 1);
  const uint16_t quantity = readBigEndian16(request + 3);
  if (quantity < 1 || quantity > 125) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  if (!rangeFits(address, quantity)) return exception(functionCode, ExceptionCode::IllegalDataAddress, response);

  response[0] = functionCode;
  response[1] = static_cast<uint8_t>(quantity * 2);
  for (uint16_t i = 0; i < quantity; ++i) {
    uint16_t value = 0;
    const ExceptionCode exceptionCode = (functionCode == ReadHoldingRegisters) ? model.readHolding(address + i, value)
                                                          : model.readInput(address + i, value);
    if (exceptionCode != ExceptionCode::None) return exception(functionCode, exceptionCode, response);
    writeBigEndian16(response + 2 + i * 2, value);
  }
  return 2u + quantity * 2u;
}

size_t writeSingleCoil(DataModel& model, const uint8_t* request, size_t length, uint8_t* response) {
  const uint8_t functionCode = WriteSingleCoil;
  if (length != 5) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  const uint16_t address = readBigEndian16(request + 1);
  const uint16_t raw = readBigEndian16(request + 3);
  if (raw != 0xFF00 && raw != 0x0000) return exception(functionCode, ExceptionCode::IllegalDataValue, response);

  const ExceptionCode exceptionCode = model.writeCoil(address, raw == 0xFF00);
  if (exceptionCode != ExceptionCode::None) return exception(functionCode, exceptionCode, response);
  for (size_t i = 0; i < 5; ++i) response[i] = request[i];  // normal response = echo of request
  return 5;
}

size_t writeSingleRegister(DataModel& model, const uint8_t* request, size_t length, uint8_t* response) {
  const uint8_t functionCode = WriteSingleRegister;
  if (length != 5) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  const ExceptionCode exceptionCode = model.writeHolding(readBigEndian16(request + 1), readBigEndian16(request + 3));
  if (exceptionCode != ExceptionCode::None) return exception(functionCode, exceptionCode, response);
  for (size_t i = 0; i < 5; ++i) response[i] = request[i];
  return 5;
}

size_t writeMultipleRegisters(DataModel& model, const uint8_t* request, size_t length, uint8_t* response) {
  const uint8_t functionCode = WriteMultipleRegisters;
  if (length < 6) return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  const uint16_t address = readBigEndian16(request + 1);
  const uint16_t quantity = readBigEndian16(request + 3);
  const uint8_t byteCount = request[5];
  if (quantity < 1 || quantity > 123 || byteCount != quantity * 2 || length != 6u + byteCount) {
    return exception(functionCode, ExceptionCode::IllegalDataValue, response);
  }
  if (!rangeFits(address, quantity)) return exception(functionCode, ExceptionCode::IllegalDataAddress, response);

  // NOTE: registers are written one by one. If register 3 of 5 is rejected,
  // registers 1-2 are already written (a "partial write"). Whether that is
  // acceptable is a design question, see docs/learning-notes.md.
  for (uint16_t i = 0; i < quantity; ++i) {
    const ExceptionCode exceptionCode = model.writeHolding(address + i, readBigEndian16(request + 6 + i * 2));
    if (exceptionCode != ExceptionCode::None) return exception(functionCode, exceptionCode, response);
  }
  response[0] = functionCode;
  writeBigEndian16(response + 1, address);
  writeBigEndian16(response + 3, quantity);
  return 5;
}

}  // namespace

size_t processPdu(DataModel& model, const uint8_t* request, size_t reqLen, uint8_t* response) {
  if (reqLen < 1) return 0;  // nothing to answer
  const uint8_t functionCode = request[0];
  switch (functionCode) {
    case ReadCoils:
    case ReadDiscreteInputs:
      return readBits(model, functionCode, request, reqLen, response);
    case ReadHoldingRegisters:
    case ReadInputRegisters:
      return readRegisters(model, functionCode, request, reqLen, response);
    case WriteSingleCoil:
      return writeSingleCoil(model, request, reqLen, response);
    case WriteSingleRegister:
      return writeSingleRegister(model, request, reqLen, response);
    case WriteMultipleRegisters:
      return writeMultipleRegisters(model, request, reqLen, response);
    default:
      return exception(functionCode, ExceptionCode::IllegalFunction, response);
  }
}

}  // namespace modbus
