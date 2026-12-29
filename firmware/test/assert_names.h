// Compare states and event codes by name, so a failing test says
// "Expected 'ACCESS_GRANTED' Was 'ACCESS_DENIED'" instead of "Expected 2 Was 3".
#pragma once

#include <unity.h>

#include "DoorController.h"

#define TEST_ASSERT_EVENT(expected, actual) \
  TEST_ASSERT_EQUAL_STRING(door::eventName(expected), door::eventName(actual))

#define TEST_ASSERT_STATE(expected, actual) \
  TEST_ASSERT_EQUAL_STRING(door::stateName(expected), door::stateName(actual))
