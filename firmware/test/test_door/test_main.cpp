// Unit tests for the door logic. Time is a plain number here (a fake clock),
// so "wait 5 seconds" takes no real time and every run gives the same result.
//
// Each test keeps its own clock in `now` (milliseconds) and only moves it forward with
// `now += ...`, so the timeline reads in order and can't jump back by accident. Tests where
// no time passes use `const uint32_t now = 0`.
#include <string.h>
#include <unity.h>

#include "../assert_names.h"
#include "../run_selected.h"

#include "DoorController.h"

using namespace door;

namespace {

void type(DoorController& door, const char* keys, uint32_t now) {
  for (const char* k = keys; *k; ++k) door.keypad(*k, now);
}

Event latest(const DoorController& door) { return door.eventSlot(door.eventSeq() % kEventWindow); }

}  // namespace

void setUp() {}
void tearDown() {}

// The tests are in an anonymous namespace, so a test that main() forgets to run is an unused
// function, and the build fails (-Werror=unused-function in platformio.ini) instead of skipping it.
namespace {

void test_starts_locked_with_power_up_event() {
  const uint32_t now = 0;
  DoorController door(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_TRUE(door.lockEngaged());
  TEST_ASSERT_EQUAL_UINT16(1, door.eventSeq());
  TEST_ASSERT_EVENT(EventCode::PowerUp, latest(door).code);
}

void test_correct_pin_unlocks_and_relocks_after_unlock_time() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(2, 1234, now);
  now += 100;
  type(door, "1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  TEST_ASSERT_EVENT(EventCode::AccessGranted, latest(door).code);
  TEST_ASSERT_EQUAL_UINT16(2, latest(door).data);  // user slot

  now += 4999;  // 1 ms before the default unlock time of 5 s ends
  door.tick(now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  now += 1;  // unlock time over
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_EVENT(EventCode::Relocked, latest(door).code);
}

void test_pin_with_leading_zero() {
  const uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 42, now);  // PIN "0042"
  type(door, "42#", now);
  TEST_ASSERT_STATE(State::Locked, door.state());  // only 2 digits: denied
  type(door, "0042#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_too_short_and_too_long_entries_are_denied() {
  const uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "123#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  type(door, "12345#", now);  // starts with the right PIN, but too long
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_half_typed_pin_is_forgotten_after_the_timeout() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "12", now);
  now += kKeypadTimeoutMs + 1000;  // well past the keypad timeout: "12" is thrown away
  door.tick(now);
  now += 4000;
  type(door, "34#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_new_pin_is_accepted_after_an_earlier_entry_timed_out() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "123", now);
  now += kKeypadTimeoutMs + 1000;  // well past the keypad timeout: "123" is thrown away
  door.tick(now);
  now += 1000;
  type(door, "1234#", now);
  TEST_ASSERT_EVENT(EventCode::AccessGranted, latest(door).code);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_half_typed_pin_is_forgotten_while_the_door_is_unlocked() {
  // The timeout is about the entry, not the door state: PINs are also checked while Unlocked.
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  door.setConfig(ConfigField::UnlockTimeS, 60, now);  // a long unlock time, so the door stays open
  type(door, "1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());

  now += 1000;
  type(door, "12", now);  // someone types "12" while the door is open and walks away
  now += kKeypadTimeoutMs + 1000;
  door.tick(now);
  type(door, "34#", now);  // the next person types only the second half
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_EQUAL_UINT16(1, door.failedAttempts());
}

void test_keypad_timeout_survives_millis_wraparound() {
  // "last digit + timeout" overflows uint32_t near the wrap; reached() must still see the 5 s.
  uint32_t now = 0xFFFFFFFFu - 1000;  // 1 s before the millisecond counter wraps to 0
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "12", now);
  now += kKeypadTimeoutMs;  // wraps around (unsigned arithmetic); exactly the timeout passed
  door.tick(now);
  type(door, "34#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_slow_typist_with_short_pauses_gets_in() {
  // The timeout counts from the last key, so a steady typist with pauses just under it still gets in,
  // even though the whole PIN takes much longer than the timeout.
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  for (const char* key = "1234#"; *key; ++key) {
    now += kKeypadTimeoutMs - 1;
    door.tick(now);
    door.keypad(*key, now);
  }
  TEST_ASSERT_EVENT(EventCode::AccessGranted, latest(door).code);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_entry_kept_until_just_before_the_timeout() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "12", now);
  now += kKeypadTimeoutMs - 1;  // 1 ms before the timeout: "12" is still there
  door.tick(now);
  type(door, "34#", now);
  TEST_ASSERT_EVENT(EventCode::AccessGranted, latest(door).code);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_entry_cleared_at_exactly_the_timeout() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "12", now);
  now += kKeypadTimeoutMs;  // exactly the timeout: "12" is thrown away
  door.tick(now);
  type(door, "34#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_abandoned_entries_are_not_failed_attempts() {
  // Nobody pressed '#', so nothing was tried: no failed attempt, no event, and no lockout even
  // after more abandoned entries than the default lockout threshold (3).
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  for (int person = 0; person < 4; ++person) {
    type(door, "12", now);
    now += kKeypadTimeoutMs;
    door.tick(now);
  }
  TEST_ASSERT_EQUAL_UINT16(0, door.failedAttempts());
  TEST_ASSERT_EVENT(EventCode::ConfigChanged, latest(door).code);  // still the setPin event
  TEST_ASSERT_STATE(State::Locked, door.state());

  type(door, "1234#", now);  // the next person gets in
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_wrong_pin_blinks_red_for_a_moment() {
  // Feedback for the person at the keypad: the wrong PIN was seen and refused.
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  TEST_ASSERT_FALSE(door.redLed());  // before
  type(door, "4321#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_TRUE(door.redLed());  // the blink starts

  now += kWrongPinBlinkMs - 1;  // 1 ms before the blink ends
  door.tick(now);
  TEST_ASSERT_TRUE(door.redLed());
  now += 1;  // the blink is over
  door.tick(now);
  TEST_ASSERT_FALSE(door.redLed());
  TEST_ASSERT_STATE(State::Locked, door.state());  // a blink, not a lockout
}

void test_correct_pin_ends_the_red_blink() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "4321#", now);
  TEST_ASSERT_TRUE(door.redLed());  // blinking

  now += 100;  // the person types the right PIN straight away
  type(door, "1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  TEST_ASSERT_TRUE(door.greenLed());
  TEST_ASSERT_FALSE(door.redLed());  // never red and green together
}

void test_wrong_pin_while_open_keeps_the_led_green() {
  // The door is open (green) and someone types a wrong PIN: the attempt counts, but the LED stays
  // green, never red and green together. Starting the blink here would also make red appear
  // after the relock, if the wrong PIN came just before it.
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());  // before: open, green

  now += 1000;
  type(door, "1111#", now);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_EQUAL_UINT16(1, door.failedAttempts());  // still counted
  TEST_ASSERT_TRUE(door.greenLed());
  TEST_ASSERT_FALSE(door.redLed());

  now += door.config(ConfigField::UnlockTimeS) * 1000u;  // the door relocks
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_FALSE(door.redLed());  // no late blink after the relock
}

void test_lockout_keeps_red_solid_after_the_blink() {
  // The third wrong PIN starts a lockout: red stays on for the whole lockout, not only for the blink.
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1111#2222#3333#", now);
  TEST_ASSERT_STATE(State::LockedOut, door.state());

  now += kWrongPinBlinkMs + 1000;  // well after a blink would have ended
  door.tick(now);
  TEST_ASSERT_TRUE(door.redLed());

  now += door.config(ConfigField::LockoutTimeS) * 1000u;  // the lockout time is over
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_FALSE(door.redLed());
}

void test_star_clears_entry() {
  const uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "99*1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_empty_slot_never_matches() {
  const uint32_t now = 0;
  DoorController door(now);
  // No PINs set. 0xFFFF can't be typed anyway, but make sure nothing opens.
  type(door, "0000#", now);
  type(door, "9999#", now);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_lockout_after_threshold_and_recovery() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1111#", now);
  type(door, "2222#", now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  type(door, "3333#", now);  // 3rd failure = default threshold: lockout starts now
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  TEST_ASSERT_TRUE(door.redLed());

  now += 1000;
  type(door, "1234#", now);  // correct PIN, but locked out
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  TEST_ASSERT_EVENT(EventCode::DeniedLockedOut, latest(door).code);

  now += 29000;  // 30 s after the lockout started: the default lockout time is over
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_EQUAL_UINT16(0, door.failedAttempts());
  now += 1;
  type(door, "1234#", now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_success_resets_failed_attempts() {
  const uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1111#", now);
  type(door, "1111#", now);
  type(door, "1234#", now);
  TEST_ASSERT_EQUAL_UINT16(0, door.failedAttempts());
}

void test_remote_unlock_overrides_lockout() {
  uint32_t now = 0;
  DoorController door(now);
  type(door, "1111#1111#1111#", now);
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  now += 10;
  door.remoteUnlock(now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  TEST_ASSERT_EVENT(EventCode::RemoteUnlock, latest(door).code);
}

void test_door_forced_open_when_opened_while_locked() {
  const uint32_t now = 0;
  DoorController door(now);
  door.setDoorOpen(true, now);
  TEST_ASSERT_EVENT(EventCode::DoorForcedOpen, latest(door).code);
}

void test_no_forced_open_event_when_opened_while_unlocked() {
  uint32_t now = 0;
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1234#", now);
  now += 10;
  door.setDoorOpen(true, now);
  TEST_ASSERT_EVENT(EventCode::DoorOpened, latest(door).code);
}

void test_held_open_reported_once() {
  uint32_t now = 0;
  DoorController door(now);
  door.remoteUnlock(now);
  door.setDoorOpen(true, now);
  now += 9999;  // 1 ms before the default held-open time of 10 s
  door.tick(now);
  TEST_ASSERT_NOT_EVENT(EventCode::DoorHeldOpen, latest(door).code);
  now += 1;  // held open for 10 s
  door.tick(now);
  // Relock (5 s) happened earlier; the newest event is the held-open alarm.
  TEST_ASSERT_EVENT(EventCode::DoorHeldOpen, latest(door).code);
  const uint16_t seq = door.eventSeq();
  now += 10000;  // still open, 10 s later
  door.tick(now);
  TEST_ASSERT_EQUAL_UINT16(seq, door.eventSeq());  // no duplicate alarm
}

void test_forced_open_alarm_active_until_door_closes() {
  uint32_t now = 0;
  DoorController door(now);
  door.setDoorOpen(true, now);
  TEST_ASSERT_TRUE(door.forcedOpen());
  now += 10;
  door.remoteUnlock(now);  // unlocking afterwards doesn't end the alarm: only closing does
  TEST_ASSERT_TRUE(door.forcedOpen());
  now += 10;
  door.setDoorOpen(false, now);
  TEST_ASSERT_FALSE(door.forcedOpen());
}

void test_no_forced_open_alarm_when_relocked_while_open() {
  uint32_t now = 0;
  DoorController door(now);
  door.remoteUnlock(now);
  door.setDoorOpen(true, now);
  now += 5000;  // the default unlock time: relocked, door still open
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_FALSE(door.forcedOpen());  // opened with permission: not forced
}

void test_held_open_alarm_active_until_door_closes() {
  uint32_t now = 0;
  DoorController door(now);
  door.remoteUnlock(now);
  door.setDoorOpen(true, now);
  now += 9999;  // 1 ms before the default held-open time of 10 s
  door.tick(now);
  TEST_ASSERT_FALSE(door.heldOpen());
  now += 1;
  door.tick(now);
  TEST_ASSERT_TRUE(door.heldOpen());
  now += 10;
  door.setDoorOpen(false, now);
  TEST_ASSERT_FALSE(door.heldOpen());
}

void test_config_validation() {
  const uint32_t now = 0;
  DoorController door(now);
  TEST_ASSERT_FALSE(door.setConfig(ConfigField::UnlockTimeS, 0, now));
  TEST_ASSERT_FALSE(door.setConfig(ConfigField::LockoutThreshold, 11, now));
  TEST_ASSERT_TRUE(door.setConfig(ConfigField::UnlockTimeS, 2, now));
  TEST_ASSERT_EQUAL_UINT16(2, door.config(ConfigField::UnlockTimeS));
  TEST_ASSERT_FALSE(door.setPin(0, 10000, now));
  TEST_ASSERT_FALSE(door.setPin(kMaxUsers, 1234, now));
}

void test_event_window_keeps_newest_events() {
  const uint32_t now = 0;
  DoorController door(now);
  for (int i = 0; i < 20; ++i) type(door, "*", now);  // '*' logs nothing
  for (int i = 0; i < 20; ++i) door.setDoorOpen(i % 2 == 0, now);
  const uint16_t newest = door.eventSeq();
  for (uint8_t slot = 0; slot < kEventWindow; ++slot) {
    const Event event = door.eventSlot(slot);
    TEST_ASSERT_TRUE(event.seq > newest - kEventWindow);
    TEST_ASSERT_EQUAL_UINT16(slot, event.seq % kEventWindow);
  }
}

void test_timers_survive_millis_wraparound() {
  uint32_t now = 0xFFFFFFFFu - 1000;  // 1 s before the millisecond counter wraps to 0
  DoorController door(now);
  door.setPin(0, 1234, now);
  type(door, "1234#", now);
  now += 2000;  // wraps around (unsigned arithmetic); only 2 s passed
  door.tick(now);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  now += 3000;  // 5 s after the unlock: the default unlock time is over
  door.tick(now);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_event_seq_wraps_to_one_skipping_zero() {
  const uint32_t now = 0;
  DoorController door(now);  // PowerUp is event 1
  for (uint32_t i = 0; i < 65534; ++i) door.setPin(0, 1234, now);
  TEST_ASSERT_EQUAL_UINT16(65535, door.eventSeq());
  door.setPin(0, 1234, now);  // one more: wraps, and 0 ("empty") is skipped
  TEST_ASSERT_EQUAL_UINT16(1, door.eventSeq());
  TEST_ASSERT_EQUAL_UINT16(1, door.eventSlot(1).seq);
  TEST_ASSERT_EQUAL_UINT16(65535, door.eventSlot(65535 % kEventWindow).seq);
}

void test_every_state_and_event_has_a_name() {
  // Every code up to the last one has its own name, so failing tests and the console never say UNKNOWN.
  for (uint16_t value = 0; value <= static_cast<uint16_t>(EventCode::ConfigChanged); ++value) {
    TEST_ASSERT_TRUE_MESSAGE(strcmp(eventName(static_cast<EventCode>(value)), "UNKNOWN") != 0,
                             "an event code has no name in eventName()");
  }
  TEST_ASSERT_EQUAL_STRING("LOCKED", stateName(State::Locked));
  TEST_ASSERT_EQUAL_STRING("UNLOCKED", stateName(State::Unlocked));
  TEST_ASSERT_EQUAL_STRING("LOCKED_OUT", stateName(State::LockedOut));
  TEST_ASSERT_EQUAL_STRING("UNKNOWN", eventName(static_cast<EventCode>(999)));  // not a real code
}

}  // namespace

int main(int argc, char** argv) {
  selectTestFromArgs(argc, argv);
  UNITY_BEGIN();
  RUN_SELECTED(test_starts_locked_with_power_up_event);
  RUN_SELECTED(test_correct_pin_unlocks_and_relocks_after_unlock_time);
  RUN_SELECTED(test_pin_with_leading_zero);
  RUN_SELECTED(test_too_short_and_too_long_entries_are_denied);
  RUN_SELECTED(test_star_clears_entry);
  RUN_SELECTED(test_empty_slot_never_matches);
  RUN_SELECTED(test_lockout_after_threshold_and_recovery);
  RUN_SELECTED(test_success_resets_failed_attempts);
  RUN_SELECTED(test_remote_unlock_overrides_lockout);
  RUN_SELECTED(test_door_forced_open_when_opened_while_locked);
  RUN_SELECTED(test_no_forced_open_event_when_opened_while_unlocked);
  RUN_SELECTED(test_held_open_reported_once);
  RUN_SELECTED(test_forced_open_alarm_active_until_door_closes);
  RUN_SELECTED(test_no_forced_open_alarm_when_relocked_while_open);
  RUN_SELECTED(test_held_open_alarm_active_until_door_closes);
  RUN_SELECTED(test_config_validation);
  RUN_SELECTED(test_event_window_keeps_newest_events);
  RUN_SELECTED(test_timers_survive_millis_wraparound);
  RUN_SELECTED(test_event_seq_wraps_to_one_skipping_zero);
  RUN_SELECTED(test_half_typed_pin_is_forgotten_after_the_timeout);
  RUN_SELECTED(test_new_pin_is_accepted_after_an_earlier_entry_timed_out);
  RUN_SELECTED(test_half_typed_pin_is_forgotten_while_the_door_is_unlocked);
  RUN_SELECTED(test_keypad_timeout_survives_millis_wraparound);
  RUN_SELECTED(test_slow_typist_with_short_pauses_gets_in);
  RUN_SELECTED(test_entry_kept_until_just_before_the_timeout);
  RUN_SELECTED(test_entry_cleared_at_exactly_the_timeout);
  RUN_SELECTED(test_abandoned_entries_are_not_failed_attempts);
  RUN_SELECTED(test_every_state_and_event_has_a_name);
  RUN_SELECTED(test_wrong_pin_blinks_red_for_a_moment);
  RUN_SELECTED(test_correct_pin_ends_the_red_blink);
  RUN_SELECTED(test_wrong_pin_while_open_keeps_the_led_green);
  RUN_SELECTED(test_lockout_keeps_red_solid_after_the_blink);
  reportIfSelectedTestMissing();
  return UNITY_END();
}
