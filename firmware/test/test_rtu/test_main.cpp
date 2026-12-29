// Unit tests for Modbus RTU framing (address + PDU + CRC16), without any serial line.
//
// The expected CRCs are not computed by our own code: the first three frames are published examples
// (Modbus spec / Simply Modbus / common references), and all of them were checked against pymodbus's
// independent CRC implementation (FramerRTU.compute_CRC).
#include <unity.h>

#include "../assert_names.h"
#include "../run_selected.h"

#include "DoorController.h"
#include "DoorModbusMap.h"
#include "ModbusRtu.h"

using namespace door;

namespace {

const uint32_t now = 0;  // no time passes in these tests
const uint8_t kOurAddress = 1;

DoorController* gController = nullptr;
DoorModbusMap* gMap = nullptr;
uint8_t gResponse[modbus::kMaxRtuFrameSize];

size_t call(const uint8_t* frame, size_t length) {
  return modbus::processRtuFrame(*gMap, kOurAddress, frame, length, gResponse);
}

// The CRC as it appears on the wire: low byte, then high byte.
void assertCrcOnWire(uint8_t first, uint8_t second, const uint8_t* body, size_t length) {
  const uint16_t crc = modbus::crc16(body, length);
  TEST_ASSERT_EQUAL_HEX8(first, crc & 0xFF);
  TEST_ASSERT_EQUAL_HEX8(second, crc >> 8);
}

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

void test_crc_of_published_example_frames() {
  const uint8_t read10[] = {0x01, 0x03, 0x00, 0x00, 0x00, 0x0A};  // ... C5 CD
  const uint8_t unit17[] = {0x11, 0x03, 0x00, 0x6B, 0x00, 0x03};  // ... 76 87
  const uint8_t write[] = {0x01, 0x06, 0x00, 0x01, 0x00, 0x03};   // ... 98 0B
  assertCrcOnWire(0xC5, 0xCD, read10, sizeof(read10));
  assertCrcOnWire(0x76, 0x87, unit17, sizeof(unit17));
  assertCrcOnWire(0x98, 0x0B, write, sizeof(write));
}

void test_request_for_this_device_gets_an_rtu_reply() {
  // Read input register 0 (firmware version 0x0100) from unit 1.
  const uint8_t request[] = {0x01, 0x04, 0x00, 0x00, 0x00, 0x01, 0x31, 0xCA};
  const uint8_t expected[] = {0x01, 0x04, 0x02, 0x01, 0x00, 0xB8, 0xA0};  // address, PDU, CRC
  TEST_ASSERT_EQUAL(sizeof(expected), call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(expected, gResponse, sizeof(expected));
}

void test_exception_reply_has_address_and_crc_too() {
  // Function code 43 (device identification) is not supported: exception 01, still a full RTU frame.
  const uint8_t request[] = {0x01, 0x2B, 0x0E, 0x01, 0x00, 0x70, 0x77};
  const uint8_t expected[] = {0x01, 0xAB, 0x01, 0x9E, 0xF0};
  TEST_ASSERT_EQUAL(sizeof(expected), call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(expected, gResponse, sizeof(expected));
}

void test_damaged_frame_is_ignored() {
  // The same request with one bit flipped in the data: the CRC no longer matches, so no reply,
  // and nothing is executed.
  const uint8_t damaged[] = {0x01, 0x06, 0x00, 0x66, 0x00, 0x03, 0xA8, 0x15};  // CRC belongs to "... 00 01"
  gController->setPin(0, 1234, now);
  TEST_ASSERT_EQUAL(0, call(damaged, sizeof(damaged)));
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));  // no factory reset happened
}

void test_frame_for_another_device_is_ignored() {
  const uint8_t request[] = {0x02, 0x04, 0x00, 0x00, 0x00, 0x01, 0x31, 0xF9};  // unit 2, valid CRC
  TEST_ASSERT_EQUAL(0, call(request, sizeof(request)));
}

void test_broadcast_is_executed_without_a_reply() {
  // Address 0: write holding register 10 (PIN slot 0) = 1234. Every device does it, none answers.
  const uint8_t broadcast[] = {0x00, 0x06, 0x00, 0x0A, 0x04, 0xD2, 0x2A, 0x84};
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));  // before
  TEST_ASSERT_EQUAL(0, call(broadcast, sizeof(broadcast)));
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));
}

void test_too_short_and_too_long_frames_are_ignored() {
  const uint8_t tooShort[] = {0x01, 0x04, 0x31};  // shorter than address + function code + CRC
  TEST_ASSERT_EQUAL(0, call(tooShort, sizeof(tooShort)));
  uint8_t tooLong[modbus::kMaxRtuFrameSize + 1] = {0x01, 0x04};
  TEST_ASSERT_EQUAL(0, call(tooLong, sizeof(tooLong)));
}

void test_valid_frame_runs_the_request() {
  // Holding register 102 = 1 (factory reset hook) from unit 1, valid CRC: executed and echoed.
  const uint8_t request[] = {0x01, 0x06, 0x00, 0x66, 0x00, 0x01, 0xA8, 0x15};
  gController->setPin(0, 1234, now);
  TEST_ASSERT_EQUAL(sizeof(request), call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(request, gResponse, sizeof(request));  // write single register: echo
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));         // the reset happened
}

}  // namespace

int main(int argc, char** argv) {
  selectTestFromArgs(argc, argv);
  UNITY_BEGIN();
  RUN_SELECTED(test_crc_of_published_example_frames);
  RUN_SELECTED(test_request_for_this_device_gets_an_rtu_reply);
  RUN_SELECTED(test_exception_reply_has_address_and_crc_too);
  RUN_SELECTED(test_damaged_frame_is_ignored);
  RUN_SELECTED(test_frame_for_another_device_is_ignored);
  RUN_SELECTED(test_broadcast_is_executed_without_a_reply);
  RUN_SELECTED(test_too_short_and_too_long_frames_are_ignored);
  RUN_SELECTED(test_valid_frame_runs_the_request);
  reportIfSelectedTestMissing();
  return UNITY_END();
}
