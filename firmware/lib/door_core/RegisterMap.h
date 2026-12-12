// The Modbus register map of the mini access door.
// Human-readable version: docs/register-map.md. Keep both in sync.
// The Python side mirrors these numbers in python/door_master/registers.py.
#pragma once

#include <stdint.h>

namespace door {
namespace reg {

constexpr uint16_t kFirmwareVersion = 0x0100;  // 1.0

// Discrete inputs (FC02, read-only bits)
constexpr uint16_t DI_LOCK_ENGAGED = 0;
constexpr uint16_t DI_DOOR_OPEN = 1;
constexpr uint16_t DI_LOCKED_OUT = 2;
constexpr uint16_t DI_LED_GREEN = 3;
constexpr uint16_t DI_LED_RED = 4;
constexpr uint16_t DI_COUNT = 5;

// Coils (FC01 read, FC05 write)
constexpr uint16_t CO_REMOTE_UNLOCK = 0;  // write 1 = unlock once; always reads 0
constexpr uint16_t CO_COUNT = 1;

// Input registers (FC04, read-only)
constexpr uint16_t IR_FW_VERSION = 0;
constexpr uint16_t IR_STATE = 1;            // door::State
constexpr uint16_t IR_FAILED_ATTEMPTS = 2;
constexpr uint16_t IR_EVENT_SEQ = 3;        // seq of the newest event
constexpr uint16_t IR_UPTIME_S = 4;         // wraps after ~18 h
constexpr uint16_t IR_EVENT_BASE = 10;      // kEventWindow slots x 3 registers: seq, code, data
constexpr uint16_t IR_EVENT_REGS_PER_SLOT = 3;

// Holding registers (FC03 read, FC06/FC16 write)
constexpr uint16_t HR_CONFIG_BASE = 0;      // door::ConfigField 0..3
constexpr uint16_t HR_PIN_BASE = 10;        // kMaxUsers slots; 0..9999, 0xFFFF = empty
constexpr uint16_t HR_SIM_KEYPAD = 100;     // simulation hook: write an ASCII key; reads 0
constexpr uint16_t HR_SIM_DOOR_SENSOR = 101;  // simulation hook: 0 = closed, 1 = open

}  // namespace reg
}  // namespace door
