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
// A request whose length is known (rtuRequestLength) but that isn't complete yet: after this much
// silence it is given up as truncated (the master stopped mid-frame), so its bytes don't end up in
// front of the next request. Well above the longest pause inside a frame seen over Wokwi (53 ms), and
// well below the master's reply timeout (0.5 s on serial targets, SERIAL_TIMEOUT_S in the Python
// client): the stale bytes must be gone before the master's retry arrives, or the retry is glued
// to them and fails too. test_register_map_sync.py checks that order.
constexpr uint32_t kIncompleteFrameTimeoutMs = 200;

// The Modbus CRC16 of `length` bytes. It is sent low byte first: crc16(...) == 0xCDC5 for the
// published frame 01 03 00 00 00 0A C5 CD.
uint16_t crc16(const uint8_t* data, size_t length);

// How long the request frame that starts with these bytes will be, in bytes (address + PDU + CRC),
// as far as the Modbus spec says it from the first bytes: 8 for function codes 1-6, and
// 9 + the byte count (byte 7) for 15 and 16. Returns 0 when it can't tell: not enough bytes yet,
// a function code without a fixed layout, or a length no valid frame can have. Then the transport's
// silence rule decides where the frame ends, as before.
size_t rtuRequestLength(const uint8_t* bytes, size_t received);

// How long the line must be silent before the bytes received so far count as one (possibly
// broken) frame: kIncompleteFrameTimeoutMs while the frame's length is known but it isn't complete,
// so a pause inside it doesn't cut it; otherwise `unknownLengthSilenceMs`, the transport's 3.5
// character rule. Both adapters (the Mega and the simulator) use it, so they behave the same.
uint32_t rtuFrameEndSilenceMs(const uint8_t* bytes, size_t received, uint32_t unknownLengthSilenceMs);

// Handles one complete RTU frame for the device at `unitAddress` and writes the reply frame into
// `response` (at least kMaxRtuFrameSize bytes). Returns the reply length, or 0 when the device
// must stay silent: a damaged frame (wrong CRC, too short or too long), a frame for another device,
// or a broadcast (which is still executed).
size_t processRtuFrame(DataModel& model, uint8_t unitAddress, const uint8_t* frame, size_t length,
                       uint8_t* response);

}  // namespace modbus
