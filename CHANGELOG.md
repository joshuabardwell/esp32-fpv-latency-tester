# Changelog

Newest first.

## 2026-12-21
- Relabelled the Visor run: Visor 0.3.259 with analog mod 0.3.127 (was written x.259 / x.127);
  its CSV label, its PNG and the three-goggle strip plot are updated.
- Firmware 0.2.0 + host: raw samples are saved and results are computed on the PC. After each
  `R`/`T` line the firmware sends a `W` line with the trial's samples (100 ms before the
  stimulus to the end of the trial), packed 4 bytes each, base64, CRC-32; `set raw 0` turns it
  off. Serial is now 921600 baud (a 150 ms trace took ~6.5 s at 115200). `record` saves
  `<out>.raw.npz` and writes the CSV from it with a processing profile; `process` recomputes
  with another profile or `--set` overrides; `profile list|show|lock`. `host/detector.py` is
  a step-by-step copy of the firmware detector (float32 thresholds included) and matches the
  firmware exactly on 3 real HDZero traces. Tests: native 25 (5 new for the encoder), host 51.
  Flashed to the rig (COM3): `info` at 921600 shows fw=0.2.0, raw=1, 23.1 kHz. Transport test
  with the sensor put away (10 trials, all timeouts): 10/10 raw blocks intact, -100 to +300 ms,
  ~9180 samples and ~0.53 s each, firmware_match=10/10. Each block shows a 0.8-1.0 ms gap just
  before the stimulus: arm() computing the baseline (arm_us = -735 to -928 us), as in every
  earlier version; no samples are missed after the stimulus.
- Decided results come from host processing of raw samples, with the firmware still detecting
  live only to end each trial, because detection parameters can then be tuned on runs that
  are already recorded.
- Decided locked profiles store a SHA-256 of their parameters and refuse to load if edited,
  because results labelled with a locked profile must always mean the same parameters.
- Comparable three-goggle strip plot `runs/strip_analog_3way_2026-12-21b.png`: HDZero is the
  despike-off A/B run, so all three used the same detection (rise, delta 40, no despike).
  HDZero mean 8.72 ms, 3.96 ms below Tinkerglass and 2.97 ms below Visor (both p < 0.001).
- 30 HDZero traces (`runs/ab_traces_2026-12-21/`) replayed offline through a Python copy of the
  0.1.4 detector, which matched the firmware's result on 30/30. Despike on vs off on the same
  samples: identical on 26, later by 43, 43, 172 and 744 us on 4 (mean +33 us). All 4 are noisy
  crossings of the 40-count threshold on a slow start, not glitches, so the +0.75 ms between the
  A/B runs was run-to-run drift (peaks also drifted 1700 -> 1200 during the capture). Detection
  lags the light leaving the ADC floor (>= 5 counts for 300 us) by a median 0.28 ms, but by
  1.3-4.5 ms on 6 of 30 traces where the light sits below 40 counts before the main rise.
  No result under 3.4 ms in today's 530 HDZero trials; the first run's 0-3 ms results remain
  unexplained.
- HDZero Goggles 2 reruns on 0.1.4. `runs/analog_hdzero_g2_despike_2026-12-21.*` is invalid: JB
  moved his finger on the rig before it (median peak 1006 vs ~1650, median 11.22 ms). Back-to-back
  A/B on one untouched setup: despike on (`..._despike_2026-12-21b`) min 3.43, median 7.26,
  mean 9.47 ms (CI 8.76-10.18); despike off (`..._nodespike_2026-12-21b`) min 3.58, median 6.54,
  mean 8.72 ms (CI 8.05-9.39). Neither has anything under 3.4 ms, so the first run's 0-3 ms
  results didn't reproduce even without despike; they belong to that run's setup, cause
  unknown. Despike on vs off: +0.75 ms mean (Welch p = 0.13, Mann-Whitney p = 0.04), which
  may be run-to-run drift or despike delaying a sparse first rise; not settled.
- Firmware 0.1.4, flashed to the rig (COM3): `info` shows fw=0.1.4, despike=1, 23.2 kHz
  (was 23.3), offset 21 us kept. Detector despike, a centered median of 3 raw samples before
  the max filter, on by default (`set despike 0|1`, shown in the params line). Found while
  checking HDZero's 43 of 250 results under 4 ms (JB expects ~4 ms minimum): a candidate
  starts on any one sample above threshold and is confirmed by any sample `hold_us` later
  within `bridge_us` (10 ms), so a glitch up to 10 ms before the real rise gets reported.
  With the baseline on the ADC floor the threshold is just `delta` (40). Every glitch in the
  four goggle traces is one sample wide (up to ~240 counts). 4 new native tests (20 total).
  Not yet confirmed on hardware that this removes the sub-4 ms results.
- Decided on a median-of-3 rather than "filtered signal above threshold for all of `hold_us`",
  because the 1 ms max filter stretches a one-sample spike to 1 ms, which passes a 300 us hold.
- Strip plot of the three analog runs (one dot per trial, mean ± 95 % CI, zoomed means panel,
  Welch differences): `runs/strip_analog_3way_2026-12-21.png`. All three pairwise mean
  differences have p < 0.001. HDZero's mean doesn't drift over the run and latency doesn't
  correlate with peak (r = 0.07); its sub-4 ms trials are suspect (see the 0.1.4 entry above).
- Third analog run: HDZero Goggles 2, large spot, 2M. First trace at default brightness peaked
  at 141 counts and triggered at 50 ms (rise hidden under the ADC's ~0.1 V floor); at max
  brightness it peaked at 2534. 250/250 detected; min 0.04, median 6.14, mean 7.93 ms
  (95 % CI 7.23-8.63), p95 19.08, max 40.72, sd 5.64 ms. Spread ~0-23 ms with 2 outliers near
  40 ms. Data in `runs/analog_hdzero_g2_2026-12-21.*`, three-way plot
  `runs/compare_analog_3way_2026-12-21.png`.
- Second analog run: DJI O3 + Visor x.259 with analog mod x.127 on G3, same rig (large spot, 2M).
  250/250 detected; min 6.49, median 11.33, mean 11.69 ms (95 % CI 11.36-12.02), p95 15.70,
  max 16.69, sd 2.66 ms. Mean 1.0 ms below the Tinkerglass run, with no CI overlap, but a wider
  spread. Data in `runs/analog_o3_visor_g3_2026-12-21.*`, comparison plot
  `runs/compare_tinkerglass_visor_2026-12-21.png`.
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
