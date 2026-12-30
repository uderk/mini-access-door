// The Modbus register map of the mini access door.
// Human-readable version: docs/register-map.md. Keep both in sync.
// The Python side mirrors these numbers in python/door_master/registers.py.
#pragma once

#include <stdint.h>

namespace door {
namespace reg {

constexpr uint16_t kFirmwareVersion = 0x0100;  // 1.0

// Discrete inputs (function code 02, read-only bits)
constexpr uint16_t DISCRETE_INPUT_LOCK_ENGAGED = 0;
constexpr uint16_t DISCRETE_INPUT_DOOR_OPEN = 1;
constexpr uint16_t DISCRETE_INPUT_LOCKED_OUT = 2;
constexpr uint16_t DISCRETE_INPUT_LED_GREEN = 3;
constexpr uint16_t DISCRETE_INPUT_LED_RED = 4;  // on while locked out; a short blink after a wrong PIN
constexpr uint16_t DISCRETE_INPUT_COUNT = 5;        // how many discrete inputs (0..4), not an address

// Coils (function code 01 to read, 05 to write)
constexpr uint16_t COIL_REMOTE_UNLOCK = 0;          // write 1 = unlock once; always reads 0
constexpr uint16_t COIL_COUNT = 1;                  // how many coils (only 0), not an address

// Input registers (function code 04, read-only)
constexpr uint16_t INPUT_REG_FW_VERSION = 0;
constexpr uint16_t INPUT_REG_STATE = 1;             // door::State
constexpr uint16_t INPUT_REG_FAILED_ATTEMPTS = 2;
constexpr uint16_t INPUT_REG_EVENT_SEQ = 3;         // seq of the newest event
constexpr uint16_t INPUT_REG_UPTIME_S = 4;          // wraps after ~18 h
constexpr uint16_t INPUT_REG_EVENT_BASE = 10;       // kEventWindow slots x 3 registers: seq, code, data
constexpr uint16_t INPUT_REG_EVENT_REGS_PER_SLOT = 3;

// Holding registers (function code 03 to read, 06/16 to write)
constexpr uint16_t HOLDING_REG_CONFIG_BASE = 0;     // door::ConfigField 0..3
constexpr uint16_t HOLDING_REG_PIN_BASE = 10;       // kMaxUsers slots; 0..kMaxPin, kEmptyPin = empty
constexpr uint16_t HOLDING_REG_SIM_KEYPAD = 100;    // simulation hook: write an ASCII key; reads 0
constexpr uint16_t HOLDING_REG_SIM_DOOR_SENSOR = 101;  // simulation hook: 0 = closed, 1 = open
constexpr uint16_t HOLDING_REG_SIM_FACTORY_RESET = 102;  // simulation hook: write 1 = factory state; reads 0

}  // namespace reg
}  // namespace door
