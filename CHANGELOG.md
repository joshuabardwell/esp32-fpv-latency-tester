# Changelog

Newest first.

## 2026-12-21
- Flashed firmware 0.1.3 to the rig (COM3): `info` shows fw=0.1.3, r_load=2M, 23.3 kHz,
  offset 21 us. Relabelled the first analog run: Tinkerglass 0.5.0 (dev) with analog mod 0.6.0.
- README and firmware 0.1.3 updated with the goggle findings: R_load default 2M (two 1M in
  series), large vs small spot, sensor directly on the eyepiece with nothing between, G3 face
  sensor, `cal` vs auto-exposure (use `trace`), and the dimmed zero test. Decided the
  documented default is 2M because that is the smallest value that read the G3 screen.
- Firmware 0.1.2: `set led_duty 1-255` dims the stimulus with 250 kHz PWM. Zero test at 2M with
  the LED dimmed to goggle level (duty 17, ~630-890 counts): raw 20-25 us, mean 21 us, same as
  at full brightness and 500k. The sensor's rise adds no measurable delay; the 12.11 ms analog
  median (already net of the 21 us offset) stands.
- First real measurement: analog video, DJI O3 + Tinkerglass 0.5.0 (dev) with analog mod 0.6.0
  on G3, large spot, R_load 2M. 250/250 detected; min 9.28, median 12.11, mean 12.67 ms (95 % CI 12.44-12.91), p95 16.04,
  max 16.59 ms. Data in `runs/analog_o3_tinkerglass_g3_2026-12-21.*`. A 250-trial run
  completed without a watchdog reset.
- Firmware 0.1.1: added `led on|off` for aiming the camera and sensor; `info` reports r_load=470k.
  Flashed to the rig.
- Decided the default R_load is ~470k (README, config.h) because 100k gave only a 106-count swing
  with the LED pressed on the sensor; 2 x 1M in parallel (500k) gave 1200 counts and still
  reached 83 % of full scale on the first sample. Zero test at 500k: 50/50 at 20-26 us raw.
- First hardware test on JB's ESP32-WROOM-32 (COM3, CP210x): boot blink works, 23.3 kHz
  sample rate, zero test with the sensor taped to the LED gives median 0.02 ms (max 0.03 ms,
  50/50 detected); offset 21 us stored. The first unshielded try failed (median 1.16 ms)
  because 60 Hz room-light ripple put the threshold inside the bright level.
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
