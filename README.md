# ESP32 FPV glass-to-glass latency tester

Measures the **glass-to-glass latency** of an FPV video system (analog, HDZero, DJI,
Walksnail, ...): the time from a light turning on in front of the FPV camera to that light
appearing on the goggle or monitor screen.

An ESP32 switches on an LED in the camera's view and timestamps it. A photodiode pressed
against the goggle eyepiece watches the screen, and the ESP32 timestamps the moment the
screen brightens. The difference is one latency sample. The tester repeats this hundreds of
times at random intervals, and a Python tool turns the results into a histogram and
statistics.

```
   ESP32 ──GPIO19──► LED ~~~► FPV camera ══ video link ══► goggle screen ~~~► BPW34 ──► GPIO34 (ADC)
     └────────────── t0 ───────────────────────────────────────── t_detect ──────────────┘
                                   latency = t_detect − t0
```

## Parts

| Part | Notes |
|---|---|
| ESP32 dev board, classic ESP32-WROOM-32 DevKit | PlatformIO board `esp32dev` |
| BPW34 photodiode, **clear** package | Not BPW34F/FS (those have an IR filter and barely see a screen) |
| Bright 5 mm white or red LED | The stimulus |
| 100–220 Ω resistor | LED series resistor |
| 2 MΩ resistor, or two 1 MΩ in series (plus 1M / 470k to tune) | Photodiode load, R_load. See Choosing R_load |
| 10 kΩ and 1 kΩ resistors | Sensor bias, about 0.3 V (see Wiring) |
| Jumper wires, an opaque tube or shroud, tape | Mounting and keeping room light off the sensor |

## Wiring

```
Stimulus:  GPIO19 ──[100–220 Ω]──►|── GND
                                LED (anode on the resistor side, cathode/flat side to GND)

Sensor:    3V3 ──────────── BPW34 cathode
           BPW34 anode ──┬── GPIO34
                         └──[R_load 2 MΩ]── BIAS

Bias:      3V3 ──[10 kΩ]── BIAS ──[1 kΩ]── GND
```

**The bias matters.** The ESP32 ADC reads 0 for anything below about 0.14 V. With R_load
going straight to GND, the dark level and the start of every rise are hidden, and detection
is late by an amount that depends on how fast the screen brightens. The divider lifts dark to
about 0.3 V, so it reads about 200 counts and the whole rise is visible. Check it with the
sensor covered: `stream on` should show about 200. Much more than that means room light is
getting in (the BPW34 also sees light through its sides and back).

The photodiode is **reverse-biased**: its cathode goes to 3V3. Light makes a photocurrent
flow, and photocurrent × R_load is the voltage at GPIO34, so a brighter screen reads higher.
The BPW34 responds in about 100 ns and gives far more current than an LED used as a sensor,
so the sensor itself adds little delay. Through a goggle eyepiece the current is still
small (well under 1 µA on the prototype), which is why R_load is large.

**Find the BPW34's cathode with a multimeter before wiring.** In diode mode, the meter
reads about 0.6 V when the red probe is on the anode and the black probe on the cathode.
If it's wired backwards, the sensor is forward-biased and reads close to 3V3 all the time.

Pins are set in [`firmware/include/config.h`](firmware/include/config.h). The sensor must
stay on an ADC1 pin: ADC2 can't be used while Wi-Fi is on, and keeping to ADC1 rules out
that conflict for good. The firmware turns Wi-Fi and Bluetooth off.

### Choosing R_load

The voltage at GPIO34 is the photocurrent times R_load, so a dimmer screen needs a larger
R_load. The ESP32 ADC also reads 0 for anything below about 0.1 V, so a weak signal can
vanish entirely rather than just read low.

On the prototype (DJI Goggles 3, sensor on the eyepiece):

| R_load | Result |
|---|---|
| 100 kΩ | Only 106 counts even with the LED pressed on the sensor |
| 500 kΩ (two 1 MΩ in parallel) | 1200 counts on the LED, but 0 from the goggle screen |
| **2 MΩ (two 1 MΩ in series)** | Goggle screen's first rise reached about 800 counts |

So start at **2 MΩ for goggles**. A brighter display, such as a monitor with the sensor on
the panel itself, may need less: if the bright level goes above 3900 the ADC saturates, so
step down to 1 MΩ or 470 kΩ.

A larger R_load makes the sensor slower, but the detector only needs the first 40 counts of
the rise. At 2 MΩ, with the LED dimmed to goggle brightness, the first sample after the LED
turned on (about 25 µs) already read 304 counts, and the zero test gave the same 21 µs as at
500 kΩ. That test can't show the delay from a hidden dark level (see Wiring), because the LED
turns on almost instantly and a screen doesn't. Check this on your own rig with the dimmed zero test (Calibration, step 4).

`cal` (below) reports the dark and bright levels. On a screen it can under-read: see
Calibration, step 3.

**Shield the sensor from room light.** Unshielded, room lighting added a 60 Hz ripple of
about ±50 counts. The detector raised its threshold to clear that ripple, which delayed
detection by up to half a ripple cycle. Tape and dark fabric around the sensor removed it.

## Mechanical setup

1. **Stimulus LED:** place it in front of the FPV camera. A sheet of paper in front of the LED
   makes a soft, even glow. `led on` holds it on while you aim (`led off` to finish).
   - **Small spot (preferred):** about 10–20 % of the frame, near the center. A full-frame
     flash makes video encoders and auto-exposure behave differently from normal flying.
   - **Large spot (what works on goggles so far):** a goggle eyepiece is a magnifier, so a
     sensor pressed on it collects light from most of the screen at once. On the prototype a
     small spot changed that total too little to detect, and a 1–2 cm tube to narrow the
     sensor's view let through almost nothing at 500 kΩ. With the LED close to the camera so
     its glow fills most of the frame, detection worked. A large spot narrows the spread of
     results, because some part of it is always captured and drawn soon after the flash, so
     label large-spot runs and compare them only with each other.
2. **Sensor:** put the BPW34 directly on the goggle eyepiece (or the monitor), **chip side
   facing the screen**, with nothing between them: on the prototype even clear double-sided
   tape cut the signal to nothing. Shield it from room light with tape and dark fabric.
3. **Goggles that turn the screen off when nobody is wearing them** (DJI Goggles 3 does)
   need their face sensor kept triggered. On the Goggles 3 it is not an infrared sensor, so
   tape over it does nothing; it appears to be capacitive and needs something conductive
   against it.
4. **Sensor position matters.** Screens refresh from top to bottom, so a spot lower on the
   screen lights up later in each frame. When comparing systems, keep the spot and sensor in
   the same place.
5. **Screen at maximum brightness**, with image enhancement off. Brightness controls that work
   by PWM dimming make the screen flicker, which adds error.

## Firmware

Requires [PlatformIO](https://platformio.org/) (the VS Code extension or the CLI).

```
cd firmware
pio run -e esp32dev                          # build
pio run -e esp32dev -t upload --upload-port COM5    # flash (use your board's port)
pio device monitor -b 921600                 # serial console
```

The platform is pinned to `espressif32@6.12.0` (Arduino-ESP32 2.0.17), because the sampler
uses the ESP-IDF 4.4 ADC driver.

### On boot

The stimulus LED **blinks twice**. If it doesn't, check the LED's polarity. The firmware then
prints `info`, including the measured sample rate, followed by `# ready`.

### Serial commands (921600 baud, one per line)

| Command | What it does |
|---|---|
| `info` | Firmware version, pins, measured sample rate (1 s), current parameters |
| `cal` | Measures the dark level (LED off) and the bright level (LED on), 500 ms each after a 300 ms settle. Reports levels, noise and swing, warns about a weak or saturated signal, and stores the levels for `half` mode |
| `run [N]` | N trials (default 250). Send `s` to stop after the current trial. Each result line is followed by the trial's raw samples (`W,` line, see below) unless `set raw 0` |
| `zero [N]` | Same as `run`, but labelled zero-reference. Stores the mean as the offset |
| `offset <us>` | Sets the offset manually (`offset 0` clears it). Saved in flash |
| `set <param> <value>` | Changes a parameter (table below) |
| `trace` | One trial, printing every raw sample from 50 ms before the stimulus to 100 ms after |
| `stream on` / `stream off` | Continuous live readings: `V,<t_ms>,<mean>,<min>,<max>` per block |
| `led on` / `led off` | Holds the stimulus LED on, for aiming the camera and placing the sensor. Combine with `stream on` to watch the reading while you move the sensor. Any `run`, `zero`, `trace` or `cal` turns it off |
| `help` | Lists the commands |

Output is line-based. Lines starting with `#` are comments and metadata:

```
# run start n=250 mode=rise win_us=1000 delta=40 k=6 hold_us=300 offset_us=0 bridge_us=10000 ...
# run kind=run fw=0.2.0
R,<trial>,<raw_us>,<latency_us>,<baseline>,<peak>
W,<trial>,<n>,<t_first_us>,<arm_us>,<base64 samples>,<crc32>
T,<trial>,timeout
W,<trial>,...
# run end ok=248 timeout=2
```

`raw_us` is the time from the stimulus to detection. `latency_us` is `raw_us` minus the
offset. `baseline` and `peak` are in ADC counts (12-bit, 0–4095).

A `W` line holds the trial's raw samples, from 100 ms before the stimulus to the end of
the trial (detection + `post_ms`, or the timeout): about 3000 samples, sent in ~0.2 s.
`t_first_us` is the first sample's time and `arm_us` the moment the detector took its
baseline, both relative to the stimulus. Each sample is 4 bytes, little-endian: `uint16`
microseconds since the previous sample (0 for the first), then `uint16` ADC value. The bytes
are base64-encoded; `crc32` (hex) is the zlib CRC-32 of the bytes, so the host can reject a
damaged line.

### Parameters (`set`)

| Param | Default | Meaning |
|---|---|---|
| `mode` | `rise` | `rise`: trigger on a rise above the dark baseline. `half`: trigger at 50 % between the `cal` dark and bright levels |
| `win_us` | 1000 | Max-filter window. Must be longer than the screen's dark PWM off-time (see Detection) |
| `delta` | 40 | Minimum rise above the baseline, in counts |
| `k` | 6 | Noise multiplier: the rise must also exceed k × noise |
| `hold_us` | 300 | The light must still be there this long after the crossing |
| `bridge_us` | 10000 | Longest dark gap allowed inside one detection (covers PWM down to ~100 Hz) |
| `despike` | 1 | 1: median of 3 raw samples before detection, which removes one-sample glitches. 0: off, for a screen whose PWM on-phase is only one sample long (see Detection) |
| `baseline_ms` | 50 | Baseline window before the stimulus |
| `dark`, `bright` | from `cal` | Levels for `half` mode |
| `gap_min_ms`, `gap_max_ms` | 400, 900 | Random dark interval before each trial (uniform) |
| `timeout_ms` | 300 | Trial gives up if nothing is detected within this time |
| `post_ms` | 20 | Sampling continues this long after detection, to find the peak |
| `stream_ms` | 20 | Block length for `stream on` |
| `raw` | 1 | 1: send each trial's raw samples during `run` / `zero`. 0: result lines only |
| `led_duty` | 255 | Stimulus brightness, 1–255. Below 255 the LED is driven by 250 kHz PWM, which the sensor sees as a steady, dimmer light. Use it to run the zero test at the same light level as the screen (see Calibration) |

Parameters reset to defaults on reboot, except the offset. Every run header echoes them, so
each recorded file records the settings it was made with.

## Detection

The ADC is read in a tight loop on core 1, and every sample is timestamped (aim: ≥10 kHz;
`info` reports the actual rate). Each trial:

1. LED off, then wait a **random 400–900 ms**. A fixed interval would lock the samples to the
   camera's and display's frame timing and bias the result.
2. **Despike:** every raw sample is replaced by the median of itself and its two
   neighbours, keeping its own timestamp. This removes single-sample glitches from the
   ADC or electrical pickup. A real step still reports its first bright sample. A PWM
   on-phase only one sample long is lost; if a `trace` shows a screen like that,
   `set despike 0`.
3. **Baseline:** over the last 50 ms before the stimulus, take the median of the
   max-filtered signal, and estimate the noise as 1.4826 × MAD.
4. LED on, timestamp `t0`.
5. **Trigger** on the first sample where the max-filtered signal exceeds
   `baseline + max(delta, k × noise)` (`rise` mode) or `(dark + bright) / 2` (`half` mode).
   The trigger counts only if the light is still there `hold_us` later, with no dark gap
   longer than `bridge_us` in between. A lone spike fails that test, but a spike less than
   `bridge_us` before the real rise would pass it, and its time would be reported: that is
   what step 2 prevents.
6. LED off, and the result line is printed.

**Max filter:** this is a running maximum over `win_us`. On a screen that is dimmed by
PWM (common on OLED goggles and LCD backlights), it turns the pulses into a steady envelope.
For a dark level that pulses too (a backlit LCD), it keeps the baseline at the top of those
pulses, so they don't trigger. For that to work, `win_us` must be longer than the PWM
off-time. A 240 Hz backlight at 30 % duty is dark for 2.9 ms, so use `set win_us 5000`.
Run `trace` on any new display to see what its signal looks like.

**Reported time:** the timestamp of the first sample of the crossing. A trailing max filter
passes a rising edge through on the same sample, so it adds no delay to rising edges, and no
correction is applied. Each sample's timestamp is the midpoint of its ADC conversion.

`rise` mode reports when the screen *starts* to change, which for an OLED is almost the
same as fully on. `half` mode (the DispLagBox / IDMS convention) reports the 50 % point,
which on a slow LCD can be several milliseconds later. Say which mode you used when you
publish numbers.

## Host tool

```
cd host
pip install -r requirements.txt

python latency.py ports                               # list serial ports
python latency.py send --port COM5 cal                # any firmware command
python latency.py record --port COM5 --zero --n 50 --label "zero" --out runs/zero.csv
python latency.py record --port COM5 --n 250 --label "DJI O4 race" --out runs/dji.csv
python latency.py plot runs/dji.csv                   # histogram + stats PNG
python latency.py compare runs/dji.csv runs/hdzero.csv --out runs/compare.png
python latency.py trace --port COM5 --out runs/trace_dji.csv
python latency.py process runs/dji.raw.npz --set delta=20      # reprocess saved raw samples
python latency.py profile list                                 # processing profiles
python latency.py curves runs/dji.raw.npz                      # signal of every trial, overlaid
python latency.py curves runs/dji.raw.npz --trial 12           # one trial (repeatable)
python latency.py curves runs/dji.raw.npz --each               # one PNG per trial
```

- `record` prints its progress and the time left after every trial. It saves every trial's raw samples in `<out>.raw.npz`, then computes the results
  CSV from them on the PC with a processing profile (`--profile`, default `default`). The
  CSV's `#` header holds the label, date, firmware info, the firmware's parameters and the
  processing parameters, then a PNG is saved next to it. Ctrl-C stops the run after the
  current trial and keeps what was recorded. `--set win_us=5000` (repeatable) changes
  firmware parameters first.
- `process` recomputes results from a `.raw.npz` with a profile, plus `--set NAME=VALUE`
  overrides for trying other parameters. It writes `<run>_<profile>.csv` (or `--out`), so
  the original results stay. The header line `# processing ... firmware_match=N/M` compares
  the result with the firmware's live detection when the parameters are the same (they
  should all match); `n/a differs=...` names the parameters that differ.

- `curves` plots the recorded signal against time from a `.raw.npz`: all trials overlaid with
  their median curve, chosen trials (`--trial`), or one picture per trial in a
  `<run>_curves/` folder (`--each`, all on the same vertical scale). By default a trial's
  recording stops 20 ms after detection; record with `--set post_ms=100` to see more of the
  signal, and use the same `post_ms` for runs you compare. The LED turns off when a trial's
  recording ends, so the turn-off isn't shown. Volts are approximate (typical ESP32 curve,
  not calibrated); `--counts` shows the ADC values.

### Mains hum: the `dehum60` profile

A 2 MΩ sensor picks up mains hum (about 100 counts on the prototype), and the detector raises
its threshold to clear it, which delays detection. The `dehum60` profile removes it from the
raw samples on the PC: it fits 60 Hz and its harmonics to the dark samples before the LED turns
on and subtracts that wave from the whole trial. With the hum gone it uses a 30-count threshold.

```
python latency.py record --port COM5 --n 250 --profile dehum60 --label "DJI O4 race" --out runs/dji.csv
python latency.py process runs/dji.raw.npz --profile dehum60       # a run already recorded
```

- Use it with the biased sensor, and use the same profile for every run you compare.
- `hum_hz` can be 50 or 60 (0 = off, the default). It exists only on the PC, not in the firmware.
- Its `bridge_us` is 1 ms instead of 10, because the LED switching on puts a small blip in the
  first 0.2 ms that a long bridge can join to the real rise. A screen with dark gaps longer
  than 1 ms (slow PWM) needs a longer bridge.
- Its `blank_us` ignores the first 0.5 ms after the LED turns on, for the same blip. Use the
  `default` profile for zero tests, which detect within that time.
- `curves` still draws the signal as recorded, hum included.

### Raw samples and processing profiles

The firmware still detects live, to end each trial, but the recorded results come from the
raw samples, processed by `host/detector.py`: a copy of the firmware detector that gives the
same answer on the same samples (checked by the tests against real traces). So detection
can be tuned after the fact on runs that are already recorded.

A processing profile is a JSON file in `host/profiles/` holding every detector parameter
(the `set` parameters: `mode`, `win_us`, `delta`, `k`, `hold_us`, `bridge_us`, `despike`,
`baseline_ms`, `post_ms`, `timeout_ms`, and `dark` / `bright`, where 0 / 0 means "use the
run's `cal` levels"). `default` is the firmware defaults and stays unlocked for trying
things. Once a set of parameters is chosen, save it as a new profile and run
`latency.py profile lock NAME`: the file then stores a hash of its parameters, and the tool
refuses to use it if it is edited. Results made with a locked profile name are reproducible;
to change them, make a new profile.

Processing can only find a rise inside the recorded window: up to `post_ms` after the
firmware's own detection. Raise `post_ms` on the rig if a profile needs more room.

- Older runs (before firmware 0.2.0, or `set raw 0`) have no raw samples; their CSV holds the
  firmware's results and says `# processing none`.
- `plot` draws a histogram in 1 ms bins with min, median, mean with its 95 % confidence
  interval (Student's t), p95, max and standard deviation.
- `compare` overlays histograms, adds a box plot and prints a summary table.
- The tool never guesses a serial port: without `--port` it lists the ports and exits.
- Opening the port does **not** reset the ESP32, so the offset and `set` parameters carry
  over between commands.

## Calibration and validation

Do these in order on a new rig:

1. **Boot blink:** the LED blinks twice at power-up.
2. **Stream:** `stream on`, then cover and uncover the sensor, or point it at the screen
   while the LED blinks. The values should react. `stream off`.
3. **Cal and trace on the screen:** with the sensor on the goggle and the camera looking at
   the LED, run `cal`, then `trace` (or `latency.py trace`). `cal` measures the bright level
   0.3–0.8 s after the LED turns on. By then an analog camera's auto-exposure may have
   darkened a large spot: on the prototype `cal` reported a bright level of 44 while the
   trace showed the first rise reaching about 860. The trace is what matters: a flat dark
   baseline, then a clear rise well above the threshold at the detected time. If the dark
   level pulses, raise `win_us`. If the rise is small or absent, raise R_load. If the bright
   level goes above 3900, lower it.
4. **Zero test at screen brightness:** hold the sensor directly against the stimulus LED (no
   camera or goggles), light-shielded. The LED pressed on the sensor is far brighter than a
   screen, and a large R_load responds faster to bright light, so dim the LED to match:
   `led on`, `stream on`, then lower `set led_duty` (1–255) until the reading roughly matches
   the screen's level from the trace. `stream off`, then `zero 50` (or `record --zero`), then
   `set led_duty 255` before measuring. The median should be **under 0.2 ms**. That residual
   is the tester's own delay, and `zero` stores its mean as the offset, which is subtracted
   from later `latency_us` values and survives reboots. Results well above 0.2 ms point to a
   wiring, shielding or detection problem. Re-run it after any R_load change.
5. **Measure:** `run 250` (or `record --n 250`).

## Reading the results

- The distribution is roughly **trapezoidal**. Its width is about one camera frame plus one
  display frame, because the LED can turn on at any point in the camera's frame and the
  result can reach the screen at any point in the display's refresh. For example, a 60 fps
  camera (16.7 ms) and a 90 Hz display (11.1 ms) give a spread of about 28 ms.
- **Min and median** are the most informative numbers. Very high and very low values are
  rare, so at a few hundred trials the measured **max undercounts** the true worst case.
- The 95 % CI tells you how precisely the **mean** is known. It doesn't describe the
  spread of individual frames.
- Typical glass-to-glass figures are roughly 10–20 ms for analog and HDZero and 30–50 ms
  for DJI and Walksnail. Results far outside those ranges usually point to a setup or
  detection problem: check with `trace`.
- **Only compare systems measured on the same rig**, with the same sensor position and mode.
  Different tools disagree by 1–3 ms.

## Tests

```
cd firmware && pio test -e native     # detector tests on the PC (needs gcc, e.g. MinGW-w64 on Windows)
cd host && python -m pytest           # host tool and Python detector tests
```

The Python detector (`host/tests/test_detector.py`) runs the same synthetic cases as the
firmware tests, and must match the firmware exactly on three real HDZero traces.

The detector tests feed synthetic signals through the real detector code: a clean step,
Gaussian noise (including 10 s of dark with no false trigger), 240 Hz and 1 kHz PWM at 30 %
duty, single-sample spikes, and a 5 ms LCD-style ramp in both modes. With a board connected,
`pio test -e esp32dev` runs the same tests on the ESP32.

## Prior art

The design follows lessons from:

- **G2GDelay**: C. Bachhuber and E. Steinbach, ICIP 2016
  ([arXiv:1510.01134](https://arxiv.org/abs/1510.01134),
  [github.com/cbachhuber/G2GDelay](https://github.com/cbachhuber/G2GDelay)). Max filter,
  relative-rise detection, random intervals.
- **DispLagBox**: Stadler et al., University of Regensburg, 2020. 50 % threshold, display
  measurement practice.
- **esp-latency-test**: [github.com/finger563/esp-latency-test](https://github.com/finger563/esp-latency-test)
- The **Antmicro** video latency tester.

No code was taken from these projects.

## License

MIT, see [LICENSE](LICENSE).
