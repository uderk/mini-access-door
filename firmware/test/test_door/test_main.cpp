// Unit tests for the door logic. Time is a plain number here (a fake clock),
// so "wait 5 seconds" takes no real time and every run gives the same result.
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

void test_starts_locked_with_power_up_event() {
  DoorController door(0);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_TRUE(door.lockEngaged());
  TEST_ASSERT_EQUAL_UINT16(1, door.eventSeq());
  TEST_ASSERT_EVENT(EventCode::PowerUp, latest(door).code);
}

void test_correct_pin_unlocks_and_relocks_after_unlock_time() {
  DoorController door(0);
  door.setPin(2, 1234, 0);
  type(door, "1234#", 100);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  TEST_ASSERT_EVENT(EventCode::AccessGranted, latest(door).code);
  TEST_ASSERT_EQUAL_UINT16(2, latest(door).data);  // user slot

  door.tick(100 + 4999);  // default unlock time is 5 s
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  door.tick(100 + 5000);
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_EVENT(EventCode::Relocked, latest(door).code);
}

void test_pin_with_leading_zero() {
  DoorController door(0);
  door.setPin(0, 42, 0);  // PIN "0042"
  type(door, "42#", 0);
  TEST_ASSERT_STATE(State::Locked, door.state());  // only 2 digits: denied
  type(door, "0042#", 0);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_too_short_and_too_long_entries_are_denied() {
  DoorController door(0);
  door.setPin(0, 1234, 0);
  type(door, "123#", 0);
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  type(door, "12345#", 0);  // starts with the right PIN, but too long
  TEST_ASSERT_EVENT(EventCode::AccessDenied, latest(door).code);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_star_clears_entry() {
  DoorController door(0);
  door.setPin(0, 1234, 0);
  type(door, "99*1234#", 0);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_empty_slot_never_matches() {
  DoorController door(0);
  // No PINs set. 0xFFFF can't be typed anyway, but make sure nothing opens.
  type(door, "0000#", 0);
  type(door, "9999#", 0);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_lockout_after_threshold_and_recovery() {
  DoorController door(0);
  door.setPin(0, 1234, 0);
  type(door, "1111#", 0);
  type(door, "2222#", 0);
  TEST_ASSERT_STATE(State::Locked, door.state());
  type(door, "3333#", 0);  // 3rd failure = default threshold
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  TEST_ASSERT_TRUE(door.redLed());

  type(door, "1234#", 1000);  // correct PIN, but locked out
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  TEST_ASSERT_EVENT(EventCode::DeniedLockedOut, latest(door).code);

  door.tick(30000);  // default lockout time 30 s
  TEST_ASSERT_STATE(State::Locked, door.state());
  TEST_ASSERT_EQUAL_UINT16(0, door.failedAttempts());
  type(door, "1234#", 30001);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
}

void test_success_resets_failed_attempts() {
  DoorController door(0);
  door.setPin(0, 1234, 0);
  type(door, "1111#", 0);
  type(door, "1111#", 0);
  type(door, "1234#", 0);
  TEST_ASSERT_EQUAL_UINT16(0, door.failedAttempts());
}

void test_remote_unlock_overrides_lockout() {
  DoorController door(0);
  type(door, "1111#1111#1111#", 0);
  TEST_ASSERT_STATE(State::LockedOut, door.state());
  door.remoteUnlock(10);
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  TEST_ASSERT_EVENT(EventCode::RemoteUnlock, latest(door).code);
}

void test_door_forced_open_when_opened_while_locked() {
  DoorController door(0);
  door.setDoorOpen(true, 0);
  TEST_ASSERT_EVENT(EventCode::DoorForcedOpen, latest(door).code);
}

void test_no_forced_open_event_when_opened_while_unlocked() {
  DoorController door(0);
  door.setPin(0, 1234, 0);
  type(door, "1234#", 0);
  door.setDoorOpen(true, 10);
  TEST_ASSERT_EVENT(EventCode::DoorOpened, latest(door).code);
}

void test_held_open_reported_once() {
  DoorController door(0);
  door.remoteUnlock(0);
  door.setDoorOpen(true, 0);
  door.tick(9999);
  TEST_ASSERT_NOT_EQUAL(EventCode::DoorHeldOpen, latest(door).code);
  door.tick(10000);  // default held-open time 10 s
  // Relock (5 s) happened earlier; the newest event is the held-open alarm.
  TEST_ASSERT_EVENT(EventCode::DoorHeldOpen, latest(door).code);
  const uint16_t seq = door.eventSeq();
  door.tick(20000);
  TEST_ASSERT_EQUAL_UINT16(seq, door.eventSeq());  // no duplicate alarm
}

void test_config_validation() {
  DoorController door(0);
  TEST_ASSERT_FALSE(door.setConfig(ConfigField::UnlockTimeS, 0, 0));
  TEST_ASSERT_FALSE(door.setConfig(ConfigField::LockoutThreshold, 11, 0));
  TEST_ASSERT_TRUE(door.setConfig(ConfigField::UnlockTimeS, 2, 0));
  TEST_ASSERT_EQUAL_UINT16(2, door.config(ConfigField::UnlockTimeS));
  TEST_ASSERT_FALSE(door.setPin(0, 10000, 0));
  TEST_ASSERT_FALSE(door.setPin(kMaxUsers, 1234, 0));
}

void test_event_window_keeps_newest_events() {
  DoorController door(0);
  for (int i = 0; i < 20; ++i) type(door, "*", 0);  // '*' logs nothing
  for (int i = 0; i < 20; ++i) door.setDoorOpen(i % 2 == 0, 0);
  const uint16_t newest = door.eventSeq();
  for (uint8_t slot = 0; slot < kEventWindow; ++slot) {
    const Event event = door.eventSlot(slot);
    TEST_ASSERT_TRUE(event.seq > newest - kEventWindow);
    TEST_ASSERT_EQUAL_UINT16(slot, event.seq % kEventWindow);
  }
}

void test_timers_survive_millis_wraparound() {
  const uint32_t nearWrap = 0xFFFFFFFFu - 1000;  // 1 s before the counter wraps
  DoorController door(nearWrap);
  door.setPin(0, 1234, nearWrap);
  type(door, "1234#", nearWrap);
  door.tick(nearWrap + 2000);  // wrapped around; only 2 s passed
  TEST_ASSERT_STATE(State::Unlocked, door.state());
  door.tick(nearWrap + 5000);
  TEST_ASSERT_STATE(State::Locked, door.state());
}

void test_event_seq_wraps_to_one_skipping_zero() {
  DoorController door(0);  // PowerUp is event 1
  for (uint32_t i = 0; i < 65534; ++i) door.setPin(0, 1234, 0);
  TEST_ASSERT_EQUAL_UINT16(65535, door.eventSeq());
  door.setPin(0, 1234, 0);  // one more: wraps, and 0 ("empty") is skipped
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
  RUN_SELECTED(test_config_validation);
  RUN_SELECTED(test_event_window_keeps_newest_events);
  RUN_SELECTED(test_timers_survive_millis_wraparound);
  RUN_SELECTED(test_event_seq_wraps_to_one_skipping_zero);
  RUN_SELECTED(test_every_state_and_event_has_a_name);
  reportIfSelectedTestMissing();
  return UNITY_END();
}
