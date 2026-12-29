// Modbus RTU framing: the envelope a PDU travels in over a serial line (Wokwi in Stage B, the
// Arduino Mega in Stage C).
//
//   address (1 byte) | PDU (function code + data, see ModbusPdu.h) | CRC16 (2 bytes, low byte first)
//
// The address says which device on the bus is meant; the CRC lets the receiver drop frames that
// were damaged on the wire. Where one frame ends is decided by the transport: in RTU, by a silence
// of 3.5 characters on the line. This file gets one complete frame and doesn't deal with timing.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "ModbusPdu.h"

namespace modbus {

constexpr uint8_t kBroadcastAddress = 0;                 // every device executes it, none answers
constexpr size_t kMaxRtuFrameSize = 1 + kMaxPduSize + 2;  // 256: address + PDU + CRC

// The Modbus CRC16 of `length` bytes. It is sent low byte first: crc16(...) == 0xCDC5 for the
// published frame 01 03 00 00 00 0A C5 CD.
uint16_t crc16(const uint8_t* data, size_t length);

// Handles one complete RTU frame for the device at `unitAddress` and writes the reply frame into
// `response` (at least kMaxRtuFrameSize bytes). Returns the reply length, or 0 when the device
// must stay silent: a damaged frame (wrong CRC, too short or too long), a frame for another device,
// or a broadcast (which is still executed).
size_t processRtuFrame(DataModel& model, uint8_t unitAddress, const uint8_t* frame, size_t length,
                       uint8_t* response);

}  // namespace modbus
