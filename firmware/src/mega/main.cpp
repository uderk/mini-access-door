// Stage B/C device firmware for the Arduino Mega 2560: the door logic from lib/door_core, served as
// Modbus RTU on the USB serial port. Stage B runs it in Wokwi (env:wokwi), Stage C on the real board
// (env:mega). Like the PC simulator (src/sim), this file is only the "adapter": serial port, framing,
// clock. Keypad, LEDs and servo come later.
//
// Framing: Modbus RTU has no length field. A frame ends when the line has been silent for 3.5
// characters (about 3.6 ms at 9600 baud): 4 ms on the real board, 20 ms in the Wokwi build
// (DOOR_RTU_SILENCE_MS; over Wokwi's RFC2217 link the bytes of one request arrive with pauses, see
// learning-notes.md, design question 7). The PC simulator uses 5 ms. The limit of the rule, as in the
// simulator: a frame with a longer pause inside is cut in two, and two requests sent within that time
// are glued together; either way the CRC fails and the frame is dropped without a reply. Masters that
// wait for each reply before the next request (like pymodbus) never send two at once.
#include <Arduino.h>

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
  controller.reset(millis());  // the clock starts now
}

void loop() {
  while (Serial.available() > 0) {
    const int byte = Serial.read();
    if (frameLength < sizeof(frame)) frame[frameLength++] = static_cast<uint8_t>(byte);
    else frameTooLong = true;
    lastByteMs = millis();
  }
  if (frameLength > 0 && millis() - lastByteMs >= kSilenceMs) serveFrame();
  controller.tick(millis());
}
