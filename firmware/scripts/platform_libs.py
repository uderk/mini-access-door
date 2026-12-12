# PlatformIO pre-build script for the simulator on Windows:
#  - link the Windows socket library (ws2_32)
#  - link the GCC runtime statically, so program.exe runs without MinGW's
#    DLLs (libstdc++-6.dll etc.) on the PATH
# Linux and macOS need neither.
import sys

Import("env")  # noqa: F821  (provided by PlatformIO)

if sys.platform.startswith("win"):
    env.Append(LIBS=["ws2_32"], LINKFLAGS=["-static"])  # noqa: F821
