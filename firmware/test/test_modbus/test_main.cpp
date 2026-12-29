// Unit tests for the Modbus PDU layer and the register map, without any network.
#include <unity.h>

#include "../assert_names.h"
#include "../run_selected.h"

#include "DoorController.h"
#include "DoorModbusMap.h"
#include "ModbusPdu.h"
#include "RegisterMap.h"

using namespace door;

namespace {

// No time passes in these tests: the controller starts at this time, and the map's own clock
// (DoorModbusMap::setNow) stays at its default of 0, so every request happens at the same moment.
const uint32_t now = 0;

DoorController* gController = nullptr;
DoorModbusMap* gMap = nullptr;
uint8_t gResponse[modbus::kMaxPduSize];

size_t call(const uint8_t* request, size_t length) { return modbus::processPdu(*gMap, request, length, gResponse); }

}  // namespace

void setUp() {
  gController = new DoorController(now);
  gMap = new DoorModbusMap(*gController, /*simHooks=*/true);
}

void tearDown() {
  delete gMap;
  delete gController;
}

// The tests are in an anonymous namespace, so a test that main() forgets to run is an unused
// function, and the build fails (-Werror=unused-function in platformio.ini) instead of skipping it.
namespace {

void test_read_firmware_version() {
  const uint8_t request[] = {0x04, 0x00, 0x00, 0x00, 0x01};  // function code 04, address 0, quantity 1
  TEST_ASSERT_EQUAL(4, call(request, sizeof(request)));
  const uint8_t expected[] = {0x04, 0x02, 0x01, 0x00};
  TEST_ASSERT_EQUAL_HEX8_ARRAY(expected, gResponse, 4);
}

void test_unknown_function_code() {
  const uint8_t request[] = {0x2B, 0x0E, 0x01, 0x00};  // function code 43 (device identification): not supported
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0xAB, gResponse[0]);
  TEST_ASSERT_EQUAL_HEX8(0x01, gResponse[1]);  // illegal function
}

void test_unmapped_address() {
  const uint8_t request[] = {0x03, 0x00, 0x05, 0x00, 0x01};  // holding register 5 is a gap in the map
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x83, gResponse[0]);
  TEST_ASSERT_EQUAL_HEX8(0x02, gResponse[1]);  // illegal data address
}

void test_read_spanning_a_gap_fails() {
  const uint8_t request[] = {0x03, 0x00, 0x00, 0x00, 0x0B};  // holding registers 0..10 include the gap 4..9
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x02, gResponse[1]);
}

void test_quantity_zero_is_illegal_value() {
  const uint8_t request[] = {0x03, 0x00, 0x00, 0x00, 0x00};
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
}

void test_truncated_request_is_illegal_value() {
  const uint8_t request[] = {0x03, 0x00, 0x00};
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
}

void test_write_pin_and_read_back() {
  const uint8_t write[] = {0x06, 0x00, 0x0A, 0x04, 0xD2};  // holding register 10 = 1234
  TEST_ASSERT_EQUAL(5, call(write, sizeof(write)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(write, gResponse, 5);  // echo
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));
}

void test_out_of_range_config_is_rejected() {
  const uint8_t request[] = {0x06, 0x00, 0x00, 0x00, 0x00};  // unlock time = 0 s
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x86, gResponse[0]);
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
}

void test_write_multiple_registers() {
  // holding registers 0..1 = unlock 2 s, threshold 5
  const uint8_t request[] = {0x10, 0x00, 0x00, 0x00, 0x02, 0x04, 0x00, 0x02, 0x00, 0x05};
  TEST_ASSERT_EQUAL(5, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_UINT16(2, gController->config(ConfigField::UnlockTimeS));
  TEST_ASSERT_EQUAL_UINT16(5, gController->config(ConfigField::LockoutThreshold));
}

void test_write_multiple_is_not_atomic() {
  // holding register 0 = 2 (valid), holding register 1 = 99 (invalid): documents today's partial-write behaviour.
  const uint8_t request[] = {0x10, 0x00, 0x00, 0x00, 0x02, 0x04, 0x00, 0x02, 0x00, 0x63};
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
  TEST_ASSERT_EQUAL_UINT16(2, gController->config(ConfigField::UnlockTimeS));  // already written
}

void test_keypad_hook_unlocks() {
  gController->setPin(0, 1234, now);
  const char* keys = "1234#";
  for (const char* key = keys; *key; ++key) {
    const uint8_t request[] = {0x06, 0x00, 0x64, 0x00, static_cast<uint8_t>(*key)};  // holding register 100
    TEST_ASSERT_EQUAL(5, call(request, sizeof(request)));
  }
  const uint8_t read[] = {0x02, 0x00, 0x00, 0x00, 0x05};  // discrete inputs 0..4
  TEST_ASSERT_EQUAL(3, call(read, sizeof(read)));
  // bit0 lock engaged = 0, bit3 green LED = 1  -> 0b01000
  TEST_ASSERT_EQUAL_HEX8(0x08, gResponse[2]);
}

void test_sim_hooks_hidden_on_real_hardware() {
  DoorModbusMap hardwareMap(*gController, /*simHooks=*/false);
  const uint8_t request[] = {0x06, 0x00, 0x64, 0x00, '1'};
  TEST_ASSERT_EQUAL(2, modbus::processPdu(hardwareMap, request, sizeof(request), gResponse));
  TEST_ASSERT_EQUAL_HEX8(0x02, gResponse[1]);
}

void test_coil_value_must_be_ff00_or_0000() {
  const uint8_t request[] = {0x05, 0x00, 0x00, 0x00, 0x01};
  TEST_ASSERT_EQUAL(2, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
}

void test_remote_unlock_coil() {
  const uint8_t request[] = {0x05, 0x00, 0x00, 0xFF, 0x00};
  TEST_ASSERT_EQUAL(5, call(request, sizeof(request)));
  TEST_ASSERT_STATE(State::Unlocked, gController->state());
}

void test_factory_reset_hook_restores_power_on_state() {
  // A used device: a PIN, a changed setting, a lockout, several events.
  gController->setPin(0, 1234, now);
  gController->setConfig(ConfigField::UnlockTimeS, 2, now);
  for (const char* key = "1111#1111#1111#"; *key; ++key) gController->keypad(*key, now);
  TEST_ASSERT_STATE(State::LockedOut, gController->state());  // before

  const uint8_t reset[] = {0x06, 0x00, 0x66, 0x00, 0x01};  // holding register 102 = 1
  TEST_ASSERT_EQUAL(5, call(reset, sizeof(reset)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(reset, gResponse, 5);  // echo

  TEST_ASSERT_STATE(State::Locked, gController->state());
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));
  TEST_ASSERT_EQUAL_UINT16(5, gController->config(ConfigField::UnlockTimeS));  // default
  TEST_ASSERT_EQUAL_UINT16(0, gController->failedAttempts());
  TEST_ASSERT_EQUAL_UINT16(1, gController->eventSeq());  // a fresh event log: only POWER_UP
  TEST_ASSERT_EVENT(EventCode::PowerUp, gController->eventSlot(1).code);

  const uint8_t read[] = {0x03, 0x00, 0x66, 0x00, 0x01};  // holding register 102 reads 0
  const uint8_t readsZero[] = {0x03, 0x02, 0x00, 0x00};       // function code, byte count, value
  TEST_ASSERT_EQUAL(4, call(read, sizeof(read)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(readsZero, gResponse, 4);
}

void test_factory_reset_hook_clears_a_half_typed_entry() {
  // No lockout here, so only a surviving entry could explain the door opening.
  gController->setPin(0, 1234, now);
  for (const char* key = "12"; *key; ++key) gController->keypad(*key, now);

  const uint8_t reset[] = {0x06, 0x00, 0x66, 0x00, 0x01};
  TEST_ASSERT_EQUAL(5, call(reset, sizeof(reset)));

  gController->setPin(0, 1234, now);
  for (const char* key = "34#"; *key; ++key) gController->keypad(*key, now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, gController->eventSlot(gController->eventSeq() % kEventWindow).code);
  TEST_ASSERT_STATE(State::Locked, gController->state());  // "12" + "34" would have opened
}

void test_factory_reset_hook_counts_resets() {
  // The simulator console uses this count to notice every reset, even when several requests were
  // served before it printed (a reset followed by a PIN write leaves the event number at 2, not 1).
  TEST_ASSERT_EQUAL_UINT16(0, gMap->factoryResets());  // before
  const uint8_t reset[] = {0x06, 0x00, 0x66, 0x00, 0x01};
  const uint8_t refused[] = {0x06, 0x00, 0x66, 0x00, 0x02};
  call(reset, sizeof(reset));
  call(refused, sizeof(refused));  // a refused write is not a reset
  call(reset, sizeof(reset));
  TEST_ASSERT_EQUAL_UINT16(2, gMap->factoryResets());
}

void test_factory_reset_hook_accepts_only_1() {
  gController->setPin(0, 1234, now);
  const uint8_t zero[] = {0x06, 0x00, 0x66, 0x00, 0x00};
  const uint8_t two[] = {0x06, 0x00, 0x66, 0x00, 0x02};
  TEST_ASSERT_EQUAL(2, call(zero, sizeof(zero)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);  // illegal data value
  TEST_ASSERT_EQUAL(2, call(two, sizeof(two)));
  TEST_ASSERT_EQUAL_HEX8(0x03, gResponse[1]);
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));  // nothing was reset
}

void test_factory_reset_hook_hidden_on_real_hardware() {
  gController->setPin(0, 1234, now);
  DoorModbusMap hardwareMap(*gController, /*simHooks=*/false);
  const uint8_t reset[] = {0x06, 0x00, 0x66, 0x00, 0x01};
  TEST_ASSERT_EQUAL(2, modbus::processPdu(hardwareMap, reset, sizeof(reset), gResponse));
  TEST_ASSERT_EQUAL_HEX8(0x02, gResponse[1]);  // illegal data address: nobody can wipe a real door
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));
}

}  // namespace

int main(int argc, char** argv) {
  selectTestFromArgs(argc, argv);
  UNITY_BEGIN();
  RUN_SELECTED(test_read_firmware_version);
  RUN_SELECTED(test_unknown_function_code);
  RUN_SELECTED(test_unmapped_address);
  RUN_SELECTED(test_read_spanning_a_gap_fails);
  RUN_SELECTED(test_quantity_zero_is_illegal_value);
  RUN_SELECTED(test_truncated_request_is_illegal_value);
  RUN_SELECTED(test_write_pin_and_read_back);
  RUN_SELECTED(test_out_of_range_config_is_rejected);
  RUN_SELECTED(test_write_multiple_registers);
  RUN_SELECTED(test_write_multiple_is_not_atomic);
  RUN_SELECTED(test_keypad_hook_unlocks);
  RUN_SELECTED(test_sim_hooks_hidden_on_real_hardware);
  RUN_SELECTED(test_coil_value_must_be_ff00_or_0000);
  RUN_SELECTED(test_remote_unlock_coil);
  RUN_SELECTED(test_factory_reset_hook_restores_power_on_state);
  RUN_SELECTED(test_factory_reset_hook_clears_a_half_typed_entry);
  RUN_SELECTED(test_factory_reset_hook_counts_resets);
  RUN_SELECTED(test_factory_reset_hook_accepts_only_1);
  RUN_SELECTED(test_factory_reset_hook_hidden_on_real_hardware);
  reportIfSelectedTestMissing();
  return UNITY_END();
}
