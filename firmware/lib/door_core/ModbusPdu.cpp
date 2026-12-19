#include "ModbusPdu.h"

namespace modbus {

namespace {

uint16_t be16(const uint8_t* bytes) { return static_cast<uint16_t>((bytes[0] << 8) | bytes[1]); }

void putBe16(uint8_t* out, uint16_t value) {
  out[0] = static_cast<uint8_t>(value >> 8);
  out[1] = static_cast<uint8_t>(value & 0xFF);
}

size_t exception(uint8_t fc, ExceptionCode code, uint8_t* resp) {
  resp[0] = static_cast<uint8_t>(fc | 0x80);
  resp[1] = static_cast<uint8_t>(code);
  return 2;
}

// Address range check: addr + qty must not run past 0xFFFF.
bool rangeFits(uint16_t addr, uint16_t qty) { return static_cast<uint32_t>(addr) + qty <= 0x10000u; }

size_t readBits(DataModel& model, uint8_t fc, const uint8_t* req, size_t len, uint8_t* resp) {
  if (len != 5) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  const uint16_t addr = be16(req + 1);
  const uint16_t qty = be16(req + 3);
  if (qty < 1 || qty > 2000) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  if (!rangeFits(addr, qty)) return exception(fc, ExceptionCode::IllegalDataAddress, resp);

  const uint8_t byteCount = static_cast<uint8_t>((qty + 7) / 8);
  resp[0] = fc;
  resp[1] = byteCount;
  for (uint8_t i = 0; i < byteCount; ++i) resp[2 + i] = 0;

  for (uint16_t i = 0; i < qty; ++i) {
    bool bit = false;
    const ExceptionCode ec = (fc == ReadCoils) ? model.readCoil(addr + i, bit)
                                               : model.readDiscreteInput(addr + i, bit);
    if (ec != ExceptionCode::None) return exception(fc, ec, resp);
    if (bit) resp[2 + i / 8] |= static_cast<uint8_t>(1u << (i % 8));
  }
  return 2u + byteCount;
}

size_t readRegisters(DataModel& model, uint8_t fc, const uint8_t* req, size_t len, uint8_t* resp) {
  if (len != 5) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  const uint16_t addr = be16(req + 1);
  const uint16_t qty = be16(req + 3);
  if (qty < 1 || qty > 125) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  if (!rangeFits(addr, qty)) return exception(fc, ExceptionCode::IllegalDataAddress, resp);

  resp[0] = fc;
  resp[1] = static_cast<uint8_t>(qty * 2);
  for (uint16_t i = 0; i < qty; ++i) {
    uint16_t value = 0;
    const ExceptionCode ec = (fc == ReadHoldingRegisters) ? model.readHolding(addr + i, value)
                                                          : model.readInput(addr + i, value);
    if (ec != ExceptionCode::None) return exception(fc, ec, resp);
    putBe16(resp + 2 + i * 2, value);
  }
  return 2u + qty * 2u;
}

size_t writeSingleCoil(DataModel& model, const uint8_t* req, size_t len, uint8_t* resp) {
  const uint8_t fc = WriteSingleCoil;
  if (len != 5) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  const uint16_t addr = be16(req + 1);
  const uint16_t raw = be16(req + 3);
  if (raw != 0xFF00 && raw != 0x0000) return exception(fc, ExceptionCode::IllegalDataValue, resp);

  const ExceptionCode ec = model.writeCoil(addr, raw == 0xFF00);
  if (ec != ExceptionCode::None) return exception(fc, ec, resp);
  for (size_t i = 0; i < 5; ++i) resp[i] = req[i];  // normal response = echo of request
  return 5;
}

size_t writeSingleRegister(DataModel& model, const uint8_t* req, size_t len, uint8_t* resp) {
  const uint8_t fc = WriteSingleRegister;
  if (len != 5) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  const ExceptionCode ec = model.writeHolding(be16(req + 1), be16(req + 3));
  if (ec != ExceptionCode::None) return exception(fc, ec, resp);
  for (size_t i = 0; i < 5; ++i) resp[i] = req[i];
  return 5;
}

size_t writeMultipleRegisters(DataModel& model, const uint8_t* req, size_t len, uint8_t* resp) {
  const uint8_t fc = WriteMultipleRegisters;
  if (len < 6) return exception(fc, ExceptionCode::IllegalDataValue, resp);
  const uint16_t addr = be16(req + 1);
  const uint16_t qty = be16(req + 3);
  const uint8_t byteCount = req[5];
  if (qty < 1 || qty > 123 || byteCount != qty * 2 || len != 6u + byteCount) {
    return exception(fc, ExceptionCode::IllegalDataValue, resp);
  }
  if (!rangeFits(addr, qty)) return exception(fc, ExceptionCode::IllegalDataAddress, resp);

  // NOTE: registers are written one by one. If register 3 of 5 is rejected,
  // registers 1-2 are already written (a "partial write"). Whether that is
  // acceptable is a design question, see docs/learning-notes.md.
  for (uint16_t i = 0; i < qty; ++i) {
    const ExceptionCode ec = model.writeHolding(addr + i, be16(req + 6 + i * 2));
    if (ec != ExceptionCode::None) return exception(fc, ec, resp);
  }
  resp[0] = fc;
  putBe16(resp + 1, addr);
  putBe16(resp + 3, qty);
  return 5;
}

}  // namespace

size_t processPdu(DataModel& model, const uint8_t* req, size_t reqLen, uint8_t* resp) {
  if (reqLen < 1) return 0;  // nothing to answer
  const uint8_t fc = req[0];
  switch (fc) {
    case ReadCoils:
    case ReadDiscreteInputs:
      return readBits(model, fc, req, reqLen, resp);
    case ReadHoldingRegisters:
    case ReadInputRegisters:
      return readRegisters(model, fc, req, reqLen, resp);
    case WriteSingleCoil:
      return writeSingleCoil(model, req, reqLen, resp);
    case WriteSingleRegister:
      return writeSingleRegister(model, req, reqLen, resp);
    case WriteMultipleRegisters:
      return writeMultipleRegisters(model, req, reqLen, resp);
    default:
      return exception(fc, ExceptionCode::IllegalFunction, resp);
  }
}

}  // namespace modbus
