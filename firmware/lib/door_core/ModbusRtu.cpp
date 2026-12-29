#include "ModbusRtu.h"

namespace modbus {

namespace {

constexpr size_t kMinRtuFrameSize = 4;  // address + function code + CRC

}  // namespace

// The standard Modbus CRC16: start at 0xFFFF; for every bit, shift right and, when a 1 falls out,
// XOR with 0xA001 (the polynomial 0x8005, bit-reversed because the line sends low bits first).
uint16_t crc16(const uint8_t* data, size_t length) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < length; ++i) {
    crc ^= data[i];
    for (int bit = 0; bit < 8; ++bit) {
      crc = (crc & 1u) ? static_cast<uint16_t>((crc >> 1) ^ 0xA001u) : static_cast<uint16_t>(crc >> 1);
    }
  }
  return crc;
}

size_t processRtuFrame(DataModel& model, uint8_t unitAddress, const uint8_t* frame, size_t length,
                       uint8_t* response) {
  if (length < kMinRtuFrameSize || length > kMaxRtuFrameSize) return 0;  // can't be a valid frame

  const uint8_t address = frame[0];
  if (address != unitAddress && address != kBroadcastAddress) return 0;  // meant for another device

  const size_t crcAt = length - 2;
  // Low byte first. Widen to uint16_t before shifting: on AVR an int is 16 bits, and shifting a byte
  // of 0x80 or more 8 places as a signed int would be undefined behaviour.
  const uint16_t received = static_cast<uint16_t>(frame[crcAt] | (static_cast<uint16_t>(frame[crcAt + 1]) << 8));
  if (crc16(frame, crcAt) != received) return 0;  // damaged on the wire: drop it, the master retries

  const size_t pduLength = processPdu(model, frame + 1, crcAt - 1, response + 1);
  if (address == kBroadcastAddress || pduLength == 0) return 0;  // a broadcast is executed, never answered

  response[0] = unitAddress;
  const uint16_t crc = crc16(response, 1 + pduLength);
  response[1 + pduLength] = static_cast<uint8_t>(crc & 0xFF);
  response[2 + pduLength] = static_cast<uint8_t>(crc >> 8);
  return pduLength + 3;
}

}  // namespace modbus
