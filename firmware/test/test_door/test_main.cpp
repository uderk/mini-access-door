// Unit tests for the door logic. Time is a plain number here (a fake clock),
// so "wait 5 seconds" takes no real time and every run gives the same result.
#include <unity.h>

#include "DoorController.h"

using namespace door;

namespace {

void type(DoorController& c, const char* keys, uint32_t now) {
  for (const char* k = keys; *k; ++k) c.keypad(*k, now);
}

Event latest(const DoorController& c) { return c.eventSlot(c.eventSeq() % kEventWindow); }

}  // namespace

void setUp() {}
void tearDown() {}

void test_starts_locked_with_power_up_event() {
  DoorController c(0);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
  TEST_ASSERT_TRUE(c.lockEngaged());
  TEST_ASSERT_EQUAL_UINT16(1, c.eventSeq());
  TEST_ASSERT_EQUAL(EventCode::PowerUp, latest(c).code);
}

void test_correct_pin_unlocks_and_relocks_after_unlock_time() {
  DoorController c(0);
  c.setPin(2, 1234, 0);
  type(c, "1234#", 100);
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
  TEST_ASSERT_EQUAL(EventCode::AccessGranted, latest(c).code);
  TEST_ASSERT_EQUAL_UINT16(2, latest(c).data);  // user slot

  c.tick(100 + 4999);  // default unlock time is 5 s
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
  c.tick(100 + 5000);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
  TEST_ASSERT_EQUAL(EventCode::Relocked, latest(c).code);
}

void test_pin_with_leading_zero() {
  DoorController c(0);
  c.setPin(0, 42, 0);  // PIN "0042"
  type(c, "42#", 0);
  TEST_ASSERT_EQUAL(State::Locked, c.state());  // only 2 digits: denied
  type(c, "0042#", 0);
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
}

void test_too_short_and_too_long_entries_are_denied() {
  DoorController c(0);
  c.setPin(0, 1234, 0);
  type(c, "123#", 0);
  TEST_ASSERT_EQUAL(EventCode::AccessDenied, latest(c).code);
  type(c, "12345#", 0);  // starts with the right PIN, but too long
  TEST_ASSERT_EQUAL(EventCode::AccessDenied, latest(c).code);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
}

void test_star_clears_entry() {
  DoorController c(0);
  c.setPin(0, 1234, 0);
  type(c, "99*1234#", 0);
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
}

void test_empty_slot_never_matches() {
  DoorController c(0);
  // No PINs set. 0xFFFF can't be typed anyway, but make sure nothing opens.
  type(c, "0000#", 0);
  type(c, "9999#", 0);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
}

void test_lockout_after_threshold_and_recovery() {
  DoorController c(0);
  c.setPin(0, 1234, 0);
  type(c, "1111#", 0);
  type(c, "2222#", 0);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
  type(c, "3333#", 0);  // 3rd failure = default threshold
  TEST_ASSERT_EQUAL(State::LockedOut, c.state());
  TEST_ASSERT_TRUE(c.redLed());

  type(c, "1234#", 1000);  // correct PIN, but locked out
  TEST_ASSERT_EQUAL(State::LockedOut, c.state());
  TEST_ASSERT_EQUAL(EventCode::DeniedLockedOut, latest(c).code);

  c.tick(30000);  // default lockout time 30 s
  TEST_ASSERT_EQUAL(State::Locked, c.state());
  TEST_ASSERT_EQUAL_UINT16(0, c.failedAttempts());
  type(c, "1234#", 30001);
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
}

void test_success_resets_failed_attempts() {
  DoorController c(0);
  c.setPin(0, 1234, 0);
  type(c, "1111#", 0);
  type(c, "1111#", 0);
  type(c, "1234#", 0);
  TEST_ASSERT_EQUAL_UINT16(0, c.failedAttempts());
}

void test_remote_unlock_overrides_lockout() {
  DoorController c(0);
  type(c, "1111#1111#1111#", 0);
  TEST_ASSERT_EQUAL(State::LockedOut, c.state());
  c.remoteUnlock(10);
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
  TEST_ASSERT_EQUAL(EventCode::RemoteUnlock, latest(c).code);
}

void test_door_forced_open_when_opened_while_locked() {
  DoorController c(0);
  c.setDoorOpen(true, 0);
  TEST_ASSERT_EQUAL(EventCode::DoorForcedOpen, latest(c).code);
}

void test_no_forced_open_event_when_opened_while_unlocked() {
  DoorController c(0);
  c.setPin(0, 1234, 0);
  type(c, "1234#", 0);
  c.setDoorOpen(true, 10);
  TEST_ASSERT_EQUAL(EventCode::DoorOpened, latest(c).code);
}

void test_held_open_reported_once() {
  DoorController c(0);
  c.remoteUnlock(0);
  c.setDoorOpen(true, 0);
  c.tick(9999);
  TEST_ASSERT_NOT_EQUAL(EventCode::DoorHeldOpen, latest(c).code);
  c.tick(10000);  // default held-open time 10 s
  // Relock (5 s) happened earlier; the newest event is the held-open alarm.
  TEST_ASSERT_EQUAL(EventCode::DoorHeldOpen, latest(c).code);
  const uint16_t seq = c.eventSeq();
  c.tick(20000);
  TEST_ASSERT_EQUAL_UINT16(seq, c.eventSeq());  // no duplicate alarm
}

void test_config_validation() {
  DoorController c(0);
  TEST_ASSERT_FALSE(c.setConfig(ConfigField::UnlockTimeS, 0, 0));
  TEST_ASSERT_FALSE(c.setConfig(ConfigField::LockoutThreshold, 11, 0));
  TEST_ASSERT_TRUE(c.setConfig(ConfigField::UnlockTimeS, 2, 0));
  TEST_ASSERT_EQUAL_UINT16(2, c.config(ConfigField::UnlockTimeS));
  TEST_ASSERT_FALSE(c.setPin(0, 10000, 0));
  TEST_ASSERT_FALSE(c.setPin(kMaxUsers, 1234, 0));
}

void test_event_window_keeps_newest_events() {
  DoorController c(0);
  for (int i = 0; i < 20; ++i) type(c, "*", 0);  // '*' logs nothing
  for (int i = 0; i < 20; ++i) c.setDoorOpen(i % 2 == 0, 0);
  const uint16_t newest = c.eventSeq();
  for (uint8_t slot = 0; slot < kEventWindow; ++slot) {
    const Event e = c.eventSlot(slot);
    TEST_ASSERT_TRUE(e.seq > newest - kEventWindow);
    TEST_ASSERT_EQUAL_UINT16(slot, e.seq % kEventWindow);
  }
}

void test_timers_survive_millis_wraparound() {
  const uint32_t nearWrap = 0xFFFFFFFFu - 1000;  // 1 s before the counter wraps
  DoorController c(nearWrap);
  c.setPin(0, 1234, nearWrap);
  type(c, "1234#", nearWrap);
  c.tick(nearWrap + 2000);  // wrapped around; only 2 s passed
  TEST_ASSERT_EQUAL(State::Unlocked, c.state());
  c.tick(nearWrap + 5000);
  TEST_ASSERT_EQUAL(State::Locked, c.state());
}

void test_event_seq_wraps_to_one_skipping_zero() {
  DoorController c(0);  // PowerUp is event 1
  for (uint32_t i = 0; i < 65534; ++i) c.setPin(0, 1234, 0);
  TEST_ASSERT_EQUAL_UINT16(65535, c.eventSeq());
  c.setPin(0, 1234, 0);  // one more: wraps, and 0 ("empty") is skipped
  TEST_ASSERT_EQUAL_UINT16(1, c.eventSeq());
  TEST_ASSERT_EQUAL_UINT16(1, c.eventSlot(1).seq);
  TEST_ASSERT_EQUAL_UINT16(65535, c.eventSlot(65535 % kEventWindow).seq);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_starts_locked_with_power_up_event);
  RUN_TEST(test_correct_pin_unlocks_and_relocks_after_unlock_time);
  RUN_TEST(test_pin_with_leading_zero);
  RUN_TEST(test_too_short_and_too_long_entries_are_denied);
  RUN_TEST(test_star_clears_entry);
  RUN_TEST(test_empty_slot_never_matches);
  RUN_TEST(test_lockout_after_threshold_and_recovery);
  RUN_TEST(test_success_resets_failed_attempts);
  RUN_TEST(test_remote_unlock_overrides_lockout);
  RUN_TEST(test_door_forced_open_when_opened_while_locked);
  RUN_TEST(test_no_forced_open_event_when_opened_while_unlocked);
  RUN_TEST(test_held_open_reported_once);
  RUN_TEST(test_config_validation);
  RUN_TEST(test_event_window_keeps_newest_events);
  RUN_TEST(test_timers_survive_millis_wraparound);
  RUN_TEST(test_event_seq_wraps_to_one_skipping_zero);
  return UNITY_END();
}
