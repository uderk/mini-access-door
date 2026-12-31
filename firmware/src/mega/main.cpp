// Stage B/C device firmware for the Arduino Mega 2560: the door logic from lib/door_core, served as
// Modbus RTU on the USB serial port. Stage B runs it in Wokwi (env:wokwi), Stage C on the real board
// (env:mega). Like the PC simulator (src/sim), this file is only the "adapter": serial port, framing,
// clock, keypad and LEDs. The servo (lock) and the door sensor come later.
//
// Wiring (the same in diagram.json for Wokwi and on the real board):
//   4x4 keypad   rows on pins 22, 24, 26, 28; columns on pins 30, 32, 34, 36
//   green LED    pin 8 (on while Unlocked), through a 220 ohm resistor
//   red LED      pin 9 (on while LockedOut), through a 220 ohm resistor
//
// Framing: Modbus RTU has no length field. Most requests (function codes 1-6, 15, 16) still say their
// length in their first bytes (modbus::rtuRequestLength: from byte 2, for 15 and 16 from byte 7), so
// a request is served as soon as it is complete. Once its length is known, pauses between its bytes
// don't matter: it waits up to modbus::kIncompleteFrameTimeoutMs for the rest (learning-notes design
// question 7: over Wokwi's RFC2217 link pauses inside a request reached 53 ms).
// Before the length is known, and for other function codes, a frame ends after 3.5 characters of
// silence (about 3.6 ms at 9600 baud): 4 ms on the real board, 20 ms in the Wokwi build
// (DOOR_RTU_SILENCE_MS); the PC simulator uses 5 ms. There a longer pause cuts the frame in two, and
// two requests within that time are glued together: the CRC fails and the frame is dropped without
// a reply. Masters that wait for each reply before the next request (like pymodbus) never do that.
#include <Arduino.h>
#include <Keypad.h>

#include "DoorController.h"
#include "DoorModbusMap.h"
#include "ModbusRtu.h"

#ifndef DOOR_SIM_HOOKS
#define DOOR_SIM_HOOKS 0  // real hardware: the test hook registers answer "illegal address"
#endif

namespace {

const unsigned long kBaudRate = 9600;
const uint8_t kUnitAddress = 1;
#ifndef DOOR_RTU_SILENCE_MS
#define DOOR_RTU_SILENCE_MS 4  // 3.5 characters at 9600 baud, rounded up to whole milliseconds
#endif
const uint32_t kSilenceMs = DOOR_RTU_SILENCE_MS;

const uint8_t kGreenLedPin = 8;
const uint8_t kRedLedPin = 9;

// The keypad's layout. A-D are not used by the door logic: keypad() ignores them.
// keyLayout, rowPins and columnPins are not const on purpose: the Keypad library's constructor and
// makeKeymap() take non-const pointers, so adding const here breaks the build.
const uint8_t kRows = 4;
const uint8_t kColumns = 4;
char keyLayout[kRows][kColumns] = {
    {'1', '2', '3', 'A'},
    {'4', '5', '6', 'B'},
    {'7', '8', '9', 'C'},
    {'*', '0', '#', 'D'},
};
uint8_t rowPins[kRows] = {22, 24, 26, 28};
uint8_t columnPins[kColumns] = {30, 32, 34, 36};
Keypad keypad(makeKeymap(keyLayout), rowPins, columnPins, kRows, kColumns);

door::DoorController controller(0);
door::DoorModbusMap map(controller, DOOR_SIM_HOOKS != 0);

uint8_t frame[modbus::kMaxRtuFrameSize];
size_t frameLength = 0;
bool frameTooLong = false;  // more bytes than any valid frame: drop it when the silence comes
uint32_t lastByteMs = 0;
uint8_t response[modbus::kMaxRtuFrameSize];

// The line has been silent long enough: what arrived is one frame.
void serveFrame() {
  if (!frameTooLong) {
    map.setNow(millis());
    const size_t length = modbus::processRtuFrame(map, kUnitAddress, frame, frameLength, response);
    if (length > 0) {
      Serial.write(response, length);
      Serial.flush();  // wait until the reply is on the wire
    }
  }
  frameLength = 0;
  frameTooLong = false;
}

}  // namespace

void setup() {
  Serial.begin(kBaudRate);
  pinMode(kGreenLedPin, OUTPUT);
  pinMode(kRedLedPin, OUTPUT);
  controller.reset(millis());  // the clock starts now
}

void loop() {
  while (Serial.available() > 0) {
    const int receivedByte = Serial.read();
    if (frameLength < sizeof(frame)) frame[frameLength++] = static_cast<uint8_t>(receivedByte);
    else frameTooLong = true;
    lastByteMs = millis();
    // Complete by its length (function codes 1-6, 15, 16): serve it now, without waiting for the
    // silence, so pauses between the bytes of a request can no longer cut it in two.
    const size_t expected = modbus::rtuRequestLength(frame, frameLength);
    if (!frameTooLong && expected > 0 && frameLength == expected) serveFrame();
  }
  // End of a frame that isn't complete by its length: see modbus::rtuFrameEndSilenceMs.
  if (frameLength > 0) {
    const uint32_t silenceMs =
        frameTooLong ? kSilenceMs : modbus::rtuFrameEndSilenceMs(frame, frameLength, kSilenceMs);
    if (millis() - lastByteMs >= silenceMs) serveFrame();
  }

  const char key = keypad.getKey();  // 0 when no new key press (the library debounces)
  if (key != NO_KEY) controller.keypad(key, millis());

  controller.tick(millis());
  digitalWrite(kGreenLedPin, controller.greenLed() ? HIGH : LOW);
  digitalWrite(kRedLedPin, controller.redLed() ? HIGH : LOW);
}
