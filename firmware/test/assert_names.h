// Compare states and event codes by name, so a failing test says
// "Expected 'ACCESS_GRANTED' Was 'ACCESS_DENIED'" instead of "Expected 2 Was 3".
#pragma once

#include <stdio.h>
#include <unity.h>

#include "DoorController.h"

#define TEST_ASSERT_EVENT(expected, actual) \
  TEST_ASSERT_EQUAL_STRING(door::eventName(expected), door::eventName(actual))

#define TEST_ASSERT_STATE(expected, actual) \
  TEST_ASSERT_EQUAL_STRING(door::stateName(expected), door::stateName(actual))

// Unity has no "not equal" for strings, and its TEST_ASSERT_NOT_EQUAL only says "Expected Not-Equal".
// This one names the event that should not have happened: "Expected any event except 'DOOR_HELD_OPEN'".
#define TEST_ASSERT_NOT_EVENT(unexpected, actual)                                                   \
  do {                                                                                              \
    const door::EventCode unexpectedCode = (unexpected);                                            \
    if (unexpectedCode == (actual)) {                                                               \
      static char message[80];                                                                      \
      snprintf(message, sizeof(message), "Expected any event except '%s'", door::eventName(unexpectedCode)); \
      TEST_FAIL_MESSAGE(message);                                                                   \
    }                                                                                               \
  } while (0)
