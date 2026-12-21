# ESP32 FPV glass-to-glass latency tester

Firmware (`firmware/`, PlatformIO) and host tool (`host/latency.py`). README.md covers wiring,
commands and detection; HANDOFF.md (local only, git-ignored) is the original spec.

## Rules
- Hardware design rules are in HANDOFF.md §3 and §8. Never implement the reverse-biased-LED
  sensor, use ADC2 pins, enable Wi-Fi, or use fixed inter-trial intervals.
- Never flash firmware or choose a serial port without JB's confirmation.
- `pio test -e native` and `python -m pytest host` must pass before any commit.
- PlatformIO is at `~/.platformio/penv/Scripts/pio.exe` (not on PATH). gcc for the native
  tests is WinLibs MinGW-w64 (winget `BrechtSanders.WinLibs.POSIX.UCRT`); if `pio test -e native`
  can't find g++, put its `mingw64\bin` on PATH for that command.
- Public repo: TODO.md, HANDOFF.md and `runs/` stay git-ignored.
