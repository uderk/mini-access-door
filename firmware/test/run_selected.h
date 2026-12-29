// Run one test by name, for debugging a single test in VS Code.
//
// main() calls selectTestFromArgs(argc, argv) and uses RUN_SELECTED(test) instead of RUN_TEST(test).
// Without a name (`pio test`), every test runs as before. With a name as the first argument (the
// "Debug one C++ test" launch configuration in .vscode/launch.json passes it), only that test runs.
// Unity's own -n option only works with Unity's generated test runners, which this project doesn't use.
#pragma once

#include <stdio.h>
#include <string.h>
#include <unity.h>

namespace {

const char* gSelectedTest = nullptr;  // null: run every test
bool gSelectedTestFound = false;

void selectTestFromArgs(int argc, char** argv) {
  gSelectedTest = argc > 1 ? argv[1] : nullptr;
}

bool isSelected(const char* testName) {
  if (gSelectedTest == nullptr) return true;
  if (strcmp(gSelectedTest, testName) != 0) return false;
  gSelectedTestFound = true;
  return true;
}

// Call before UNITY_END(): a mistyped name would otherwise look like a run with no failures.
void reportIfSelectedTestMissing() {
  if (gSelectedTest != nullptr && !gSelectedTestFound) {
    printf("\nNo test named '%s' in this file. Check the name, and that main() runs it.\n", gSelectedTest);
  }
}

}  // namespace

#define RUN_SELECTED(test)                \
  do {                                    \
    if (isSelected(#test)) RUN_TEST(test); \
  } while (0)
