# Changelog

Newest first.

## 2026-12-21
- First version: firmware (sampler on core 1, trial runner, `info` / `cal` / `run` / `zero` /
  `offset` / `set` / `trace` / `stream`), detector library with 16 native unit tests, host tool
  (`record` / `plot` / `compare` / `trace` / `send`) with 17 pytest tests, README. Published
  as the public GitHub repo esp32-fpv-latency-tester (MIT). Not yet run on hardware.
- Decided a detection candidate survives dark gaps up to `bridge_us` (10 ms) instead of only
  the max-filter window, because with a 1 ms window a 240 Hz PWM screen would otherwise
  sometimes detect one PWM period (4.2 ms) late.
- Decided the max-filter window stays at the spec's 1 ms default, and the README tells users
  to raise `win_us` above the dark PWM off-time for backlit LCDs, because a longer default
  would widen the spike filter on OLED goggles for no benefit.
- Decided only the zero offset persists across reboots (NVS); other parameters reset,
  because every run header records them anyway.
- Decided HANDOFF.md stays local and git-ignored, because it is written as instructions to
  an AI; README.md carries what readers need.
- Set up the project: TODO.md, CHANGELOG.md, git repo with `.git` and `firmware/.pio` Dropbox-ignored.
- Decided the board is the classic ESP32-WROOM-32 DevKit (PlatformIO `board = esp32dev`) because JB confirmed an ESP32S ESP-WROOM-32.
