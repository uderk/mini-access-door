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
  // The valid reset request from test_valid_frame_runs_the_request, with one CRC byte changed.
  // If it were accepted, the reset would really happen and the PIN would be gone.
  const uint8_t damaged[] = {0x01, 0x06, 0x00, 0x66, 0x00, 0x01, 0xA8, 0x14};  // valid ends in A8 15
  gController->setPin(0, 1234, now);
  TEST_ASSERT_EQUAL(0, call(damaged, sizeof(damaged)));
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));  // not executed
}

void test_frame_for_another_device_is_ignored() {
  // A write for unit 2, valid CRC: not answered and not executed. The pair to the broadcast test:
  // address 0 is executed, address 2 is not.
  const uint8_t request[] = {0x02, 0x06, 0x00, 0x0A, 0x04, 0xD2, 0x2B, 0x66};  // PIN slot 0 = 1234
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));  // before
  TEST_ASSERT_EQUAL(0, call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));
}

void test_broadcast_is_executed_without_a_reply() {
  // Address 0: write holding register 10 (PIN slot 0) = 1234. Every device does it, none answers.
  const uint8_t broadcast[] = {0x00, 0x06, 0x00, 0x0A, 0x04, 0xD2, 0x2A, 0x84};
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));  // before
  TEST_ASSERT_EQUAL(0, call(broadcast, sizeof(broadcast)));
  TEST_ASSERT_EQUAL_UINT16(1234, gController->pin(0));
}

void test_too_short_and_too_long_frames_are_ignored() {
  // Both frames have a valid CRC, so only the length check can reject them.
  const uint8_t tooShort[] = {0x01, 0x7E, 0x80};  // address + CRC, no function code
  TEST_ASSERT_EQUAL(0, call(tooShort, sizeof(tooShort)));

  // One byte over the maximum: address 1, then a request that would be answered if it got through
  // (function code 0 is unknown, so processPdu would send an exception reply).
  uint8_t tooLong[modbus::kMaxRtuFrameSize + 1] = {0x01};
  const size_t crcAt = sizeof(tooLong) - 2;
  const uint16_t crc = modbus::crc16(tooLong, crcAt);
  tooLong[crcAt] = static_cast<uint8_t>(crc & 0xFF);
  tooLong[crcAt + 1] = static_cast<uint8_t>(crc >> 8);
  TEST_ASSERT_EQUAL(0, call(tooLong, sizeof(tooLong)));
}

void test_shortest_and_longest_valid_frames_are_answered() {
  // The exact edges of the length check, so an off-by-one (">=" for ">") fails a test.
  // 4 bytes: address + function code + CRC. Function code 7 is not supported: an exception reply.
  const uint8_t shortest[] = {0x01, 0x07, 0x41, 0xE2};
  const uint8_t shortestReply[] = {0x01, 0x87, 0x01, 0x82, 0x30};
  TEST_ASSERT_EQUAL(sizeof(shortestReply), call(shortest, sizeof(shortest)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(shortestReply, gResponse, sizeof(shortestReply));

  // 256 bytes (kMaxRtuFrameSize): address + a 253-byte PDU (unknown function code 0) + CRC.
  uint8_t longest[modbus::kMaxRtuFrameSize] = {0x01};
  const size_t crcAt = sizeof(longest) - 2;
  const uint16_t crc = modbus::crc16(longest, crcAt);
  longest[crcAt] = static_cast<uint8_t>(crc & 0xFF);
  longest[crcAt + 1] = static_cast<uint8_t>(crc >> 8);
  const uint8_t longestReply[] = {0x01, 0x80, 0x01, 0x80, 0x00};  // exception 01, CRC from pymodbus
  TEST_ASSERT_EQUAL(sizeof(longestReply), call(longest, sizeof(longest)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(longestReply, gResponse, sizeof(longestReply));
}

void test_damaged_broadcast_is_not_executed() {
  // A broadcast never answers, so only the register shows whether it ran. One data bit flipped
  // (04 D2 -> 04 D3), CRC of the original: every device on the bus must drop it.
  const uint8_t damaged[] = {0x00, 0x06, 0x00, 0x0A, 0x04, 0xD3, 0x2A, 0x84};
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));  // before
  TEST_ASSERT_EQUAL(0, call(damaged, sizeof(damaged)));
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));
}

void test_valid_frame_runs_the_request() {
  // Holding register 102 = 1 (factory reset hook) from unit 1, valid CRC: executed and echoed.
  const uint8_t request[] = {0x01, 0x06, 0x00, 0x66, 0x00, 0x01, 0xA8, 0x15};
  gController->setPin(0, 1234, now);
  TEST_ASSERT_EQUAL(sizeof(request), call(request, sizeof(request)));
  TEST_ASSERT_EQUAL_HEX8_ARRAY(request, gResponse, sizeof(request));  // write single register: echo
  TEST_ASSERT_EQUAL_UINT16(kEmptyPin, gController->pin(0));         // the reset happened
}

void test_request_length_of_fixed_size_function_codes() {
  // Function codes 1-6: address, function code, 2-byte address, 2-byte quantity or value, CRC = 8.
  const uint8_t codes[] = {0x01, 0x02, 0x03, 0x04, 0x05, 0x06};
  for (uint8_t i = 0; i < sizeof(codes); ++i) {
    const uint8_t start[] = {0x01, codes[i]};
    TEST_ASSERT_EQUAL(8, modbus::rtuRequestLength(start, sizeof(start)));
  }
}

void test_request_length_of_multiple_writes_comes_from_the_byte_count() {
  // Function code 16, 3 registers = 6 data bytes: 1 + 1 + 2 + 2 + 1 + 6 + 2 = 15 bytes.
  const uint8_t writeRegisters[] = {0x01, 0x10, 0x00, 0x0A, 0x00, 0x03, 0x06};
  TEST_ASSERT_EQUAL(15, modbus::rtuRequestLength(writeRegisters, sizeof(writeRegisters)));
  // Function code 15, 8 coils = 1 data byte: 9 + 1 = 10 bytes.
  const uint8_t writeCoils[] = {0x01, 0x0F, 0x00, 0x00, 0x00, 0x08, 0x01};
  TEST_ASSERT_EQUAL(10, modbus::rtuRequestLength(writeCoils, sizeof(writeCoils)));
}

void test_request_length_unknown_until_enough_bytes_arrived() {
  const uint8_t addressOnly[] = {0x01};
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(addressOnly, 0));
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(addressOnly, sizeof(addressOnly)));
  // A multiple write says its length only in byte 7.
  const uint8_t sixBytes[] = {0x01, 0x10, 0x00, 0x0A, 0x00, 0x03};
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(sixBytes, sizeof(sixBytes)));
}

void test_request_length_unknown_for_other_function_codes() {
  // Function code 43 has no fixed layout: the silence decides, as before.
  const uint8_t identification[] = {0x01, 0x2B, 0x0E, 0x01, 0x00, 0x70, 0x77};
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(identification, sizeof(identification)));
}

void test_request_length_unknown_when_no_valid_frame_is_that_long() {
  // The byte count is byte 7 (the bytes before it, quantity 0x007F, don't matter here).
  // Byte count 247: 9 + 247 = 256 bytes, exactly the longest RTU frame: trusted.
  const uint8_t longest[] = {0x01, 0x10, 0x00, 0x00, 0x00, 0x7F, 247};
  TEST_ASSERT_EQUAL(256, modbus::rtuRequestLength(longest, sizeof(longest)));
  // Byte count 248: 257 bytes, one more than any RTU frame: not trusted.
  const uint8_t oneTooLong[] = {0x01, 0x10, 0x00, 0x00, 0x00, 0x7F, 248};
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(oneTooLong, sizeof(oneTooLong)));
  // Byte count 255: 264 bytes, far too long: not trusted.
  const uint8_t absurd[] = {0x01, 0x10, 0x00, 0x00, 0x00, 0x7F, 0xFF};
  TEST_ASSERT_EQUAL(0, modbus::rtuRequestLength(absurd, sizeof(absurd)));
}

void test_frame_of_known_length_waits_longer_for_its_missing_bytes() {
  const uint32_t shortSilenceMs = 4;
  // The length is known (function code 3: 8 bytes), 3 bytes are there: wait for the rest.
  const uint8_t started[] = {0x01, 0x03, 0x00};
  TEST_ASSERT_EQUAL_UINT32(modbus::kIncompleteFrameTimeoutMs,
                           modbus::rtuFrameEndSilenceMs(started, sizeof(started), shortSilenceMs));
  // The length isn't known yet (only the address), or never (function code 43): the short silence.
  const uint8_t addressOnly[] = {0x01};
  TEST_ASSERT_EQUAL_UINT32(shortSilenceMs,
                           modbus::rtuFrameEndSilenceMs(addressOnly, sizeof(addressOnly), shortSilenceMs));
  const uint8_t identification[] = {0x01, 0x2B, 0x0E};
  TEST_ASSERT_EQUAL_UINT32(shortSilenceMs,
                           modbus::rtuFrameEndSilenceMs(identification, sizeof(identification), shortSilenceMs));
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
  RUN_SELECTED(test_damaged_broadcast_is_not_executed);
  RUN_SELECTED(test_shortest_and_longest_valid_frames_are_answered);
  RUN_SELECTED(test_valid_frame_runs_the_request);
  RUN_SELECTED(test_request_length_of_fixed_size_function_codes);
  RUN_SELECTED(test_request_length_of_multiple_writes_comes_from_the_byte_count);
  RUN_SELECTED(test_request_length_unknown_until_enough_bytes_arrived);
  RUN_SELECTED(test_request_length_unknown_for_other_function_codes);
  RUN_SELECTED(test_request_length_unknown_when_no_valid_frame_is_that_long);
  RUN_SELECTED(test_frame_of_known_length_waits_longer_for_its_missing_bytes);
  reportIfSelectedTestMissing();
  return UNITY_END();
}
