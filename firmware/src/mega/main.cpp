// Stage B/C device firmware for the Arduino Mega 2560: the door logic from lib/door_core, served as
// Modbus RTU on the USB serial port. Stage B runs it in Wokwi (env:wokwi), Stage C on the real board
// (env:mega). Like the PC simulator (src/sim), this file is only the "adapter": serial port, framing,
// clock, keypad, LEDs, lock servo, door sensor and LCD.
//
// Wiring (the same in diagram.json for Wokwi and on the real board):
//   4x4 keypad   rows on pins 22, 24, 26, 28; columns on pins 30, 32, 34, 36
//   green LED    pin 8 (on while Unlocked), through a 220 ohm resistor
//   red LED      pin 9 (solid while LockedOut, a 1 s blink after a wrong PIN), through a 220 ohm
//                resistor
//   lock servo   signal on pin 10: 0 degrees = locked, 90 degrees = open
//   door sensor  pin 11 with the internal pull-up: contact to GND = door closed, open contact =
//                door open (like a reed switch on a real door; a slide switch in Wokwi)
//                Wokwi quirk: the slide switch reads "open" at every start, whatever its position,
//                until it is clicked once. So in Wokwi the door starts open: click the switch once
//                to close it. Until then the LCD shows FORCED OPEN! and the log has DOOR_FORCED_OPEN:
//                the door reads open while locked. That is correct, not a bug (a real board powered up
//                with the door open does the same). The tests don't care: they set the door through
//                the test hook.
//   LCD 16x2     I2C backpack at address 0x27: SDA pin 20, SCL pin 21. Line 1 the state, line 2
//                the door (or its alarm).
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
#include <LiquidCrystal_I2C.h>
#include <Servo.h>
#include <Wire.h>
#include <string.h>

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
const uint8_t kServoPin = 10;
const uint8_t kDoorSensorPin = 11;

const int kLockedAngle = 0;
const int kOpenAngle = 90;
const uint32_t kDoorDebounceMs = 20;  // a contact must be stable this long before it counts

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

Servo lockServo;

const uint8_t kLcdAddress = 0x27;  // the usual address of a PCF8574 backpack, and Wokwi's default
const uint8_t kLcdColumns = 16;
const uint8_t kLcdRows = 2;
LiquidCrystal_I2C lcd(kLcdAddress, kLcdColumns, kLcdRows);
const char* lcdShown[kLcdRows] = {nullptr, nullptr};  // the text on each line (texts are string literals)
int servoAngle = -1;  // the angle last sent to the servo (-1: none yet)

// The door sensor, debounced: a new reading counts once it has been stable for kDoorDebounceMs.
bool doorOpenReading = false;     // the last raw reading
uint32_t doorReadingSinceMs = 0;  // since when the raw reading has been this value
bool doorOpenReported = false;    // the last state passed to the door logic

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

// The door contact, raw: the pull-up makes an open contact read HIGH. The one place for this rule.
bool doorContactOpen() { return digitalRead(kDoorSensorPin) == HIGH; }

// The servo angle for the current lock state.
int lockAngle() { return controller.lockEngaged() ? kLockedAngle : kOpenAngle; }

// Passes the door sensor to the door logic, debounced, and only when it changes: so the door-sensor
// test hook keeps working until the physical sensor really moves.
void readDoorSensor() {
  const uint32_t nowMs = millis();
  const bool open = doorContactOpen();
  if (open != doorOpenReading) {
    doorOpenReading = open;
    doorReadingSinceMs = nowMs;
  } else if (open != doorOpenReported && nowMs - doorReadingSinceMs >= kDoorDebounceMs) {
    doorOpenReported = open;
    controller.setDoorOpen(open, nowMs);
  }
}

const char* stateText() {
  switch (controller.state()) {
    case door::State::Locked: return "LOCKED";
    case door::State::Unlocked: return "UNLOCKED";
    case door::State::LockedOut: return "LOCKED OUT";
  }
  return "?";
}

// The door, or its alarm: an alarm is more important than the plain position.
const char* doorText() {
  if (controller.forcedOpen()) return "FORCED OPEN!";
  if (controller.heldOpen()) return "HELD OPEN!";
  return controller.doorOpen() ? "DOOR OPEN" : "DOOR CLOSED";
}

// Writes a line only when its text changes: each character costs several I2C transfers, and a
// rewrite in every loop() would keep the board busy and make the display flicker.
void showLine(uint8_t row, const char* text) {
  if (text == lcdShown[row]) return;
  lcdShown[row] = text;
  lcd.setCursor(0, row);
  lcd.print(text);
  for (size_t column = strlen(text); column < kLcdColumns; ++column) lcd.print(' ');  // clear the rest
}

void updateDisplay() {
  showLine(0, stateText());
  showLine(1, doorText());
}

// Moves the servo when the lock state changes (and only then, so it isn't sent the same angle again).
void driveLock() {
  const int angle = lockAngle();
  if (angle != servoAngle) {
    lockServo.write(angle);
    servoAngle = angle;
  }
}

}  // namespace

void setup() {
  Serial.begin(kBaudRate);
  pinMode(kGreenLedPin, OUTPUT);
  pinMode(kRedLedPin, OUTPUT);
  pinMode(kDoorSensorPin, INPUT_PULLUP);
  controller.reset(millis());  // the clock starts now
  // The angle before attach(): attach() starts the pulses at once, and without an angle the Servo
  // library would send 90 degrees (open) first, so the lock would twitch open at every start.
  servoAngle = lockAngle();
  lockServo.write(servoAngle);
  lockServo.attach(kServoPin);
  // Also starts the I2C bus (Wire) at its default 100 kHz, the most the backpack's PCF8574 is rated
  // for. A line then takes about 20 ms: fine, because showLine() writes only when the text changes.
  lcd.init();
  // The AVR Wire library waits forever by default. A bus held low (a wiring fault on the real board)
  // would then stop Modbus and the lock logic too: a display must never do that to a door. 25 ms
  // per transfer at most, and reset the bus after a timeout.
  Wire.setWireTimeout(25000, true);
  lcd.backlight();
#ifdef DOOR_START_PIN
  static_assert(DOOR_START_PIN <= door::kMaxPin, "DOOR_START_PIN must be 0..9999");
  controller.setPin(0, DOOR_START_PIN, millis());  // Wokwi build only: see platformio.ini
#endif
  doorOpenReading = doorContactOpen();
  doorOpenReported = doorOpenReading;
  controller.setDoorOpen(doorOpenReported, millis());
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
  readDoorSensor();

  controller.tick(millis());
  driveLock();
  updateDisplay();
  digitalWrite(kGreenLedPin, controller.greenLed() ? HIGH : LOW);
  digitalWrite(kRedLedPin, controller.redLed() ? HIGH : LOW);
}
