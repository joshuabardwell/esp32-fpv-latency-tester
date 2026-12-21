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
| 100 kΩ resistor (plus 47k / 220k / 470k to tune) | Photodiode load, R_load |
| Jumper wires, an opaque tube or shroud, tape | Mounting and keeping room light off the sensor |

## Wiring

```
Stimulus:  GPIO19 ──[100–220 Ω]──►|── GND
                                LED (anode on the resistor side, cathode/flat side to GND)

Sensor:    3V3 ──────────── BPW34 cathode
           BPW34 anode ──┬── GPIO34
                         └──[R_load 100 kΩ]── GND
```

The photodiode is **reverse-biased**: its cathode goes to 3V3. Light makes a photocurrent
flow, and photocurrent × R_load is the voltage at GPIO34, so a brighter screen reads higher.
Unlike an LED used as a sensor, the BPW34 delivers µA-level current and responds in about
100 ns, so the sensor adds no meaningful delay.

**Find the BPW34's cathode with a multimeter before wiring.** In diode mode, the meter
reads about 0.6 V when the red probe is on the anode and the black probe on the cathode.
If it's wired backwards, the sensor is forward-biased and reads close to 3V3 all the time.

Pins are set in [`firmware/include/config.h`](firmware/include/config.h). The sensor must
stay on an ADC1 pin: ADC2 can't be used while Wi-Fi is on, and keeping to ADC1 rules out
that conflict for good. The firmware turns Wi-Fi and Bluetooth off.

### Choosing R_load

`cal` (below) reports the dark and bright levels and suggests a change when needed:

- **Swing below 200 counts** (dim screen): use a larger R_load (220k or 470k), or shield the
  sensor better.
- **Bright level above 3900** (the ADC saturates): use a smaller R_load (47k).

A larger R_load also makes the sensor slower, but even 470 kΩ with the BPW34's ~70 pF is a
~33 µs time constant, which is small next to a 1 ms histogram bin.

## Mechanical setup

1. **Stimulus LED:** place it in front of the FPV camera so its glow covers a **small spot,
   about 10–20 % of the frame, near the center**. A sheet of paper in front of the LED makes
   a soft, even spot. Don't fill the whole frame: a full-frame flash makes video encoders and
   auto-exposure behave differently from normal flying.
2. **Sensor:** tape the BPW34 to the goggle lens (or monitor) exactly where that spot appears
   on screen, inside an opaque tube or shroud so that only the screen reaches it.
3. **Sensor position matters.** Screens refresh from top to bottom, so a spot lower on the
   screen lights up later in each frame. When comparing systems, keep the spot and sensor in
   the same place.
4. **Screen at maximum brightness**, with image enhancement off. Brightness controls that work
   by PWM dimming make the screen flicker, which adds error.

## Firmware

Requires [PlatformIO](https://platformio.org/) (the VS Code extension or the CLI).

```
cd firmware
pio run -e esp32dev                          # build
pio run -e esp32dev -t upload --upload-port COM5    # flash (use your board's port)
pio device monitor -b 115200                 # serial console
```

The platform is pinned to `espressif32@6.12.0` (Arduino-ESP32 2.0.17), because the sampler
uses the ESP-IDF 4.4 ADC driver.

### On boot

The stimulus LED **blinks twice**. If it doesn't, check the LED's polarity. The firmware then
prints `info`, including the measured sample rate, followed by `# ready`.

### Serial commands (115200 baud, one per line)

| Command | What it does |
|---|---|
| `info` | Firmware version, pins, measured sample rate (1 s), current parameters |
| `cal` | Measures the dark level (LED off) and the bright level (LED on), 500 ms each after a 300 ms settle. Reports levels, noise and swing, warns about a weak or saturated signal, and stores the levels for `half` mode |
| `run [N]` | N trials (default 250). Send `s` to stop after the current trial |
| `zero [N]` | Same as `run`, but labelled zero-reference. Stores the mean as the offset |
| `offset <us>` | Sets the offset manually (`offset 0` clears it). Saved in flash |
| `set <param> <value>` | Changes a parameter (table below) |
| `trace` | One trial, printing every raw sample from 50 ms before the stimulus to 100 ms after |
| `stream on` / `stream off` | Continuous live readings: `V,<t_ms>,<mean>,<min>,<max>` per block |
| `help` | Lists the commands |

Output is line-based. Lines starting with `#` are comments and metadata:

```
# run start n=250 mode=rise win_us=1000 delta=40 k=6 hold_us=300 offset_us=0 bridge_us=10000 ...
# run kind=run fw=0.1.0
R,<trial>,<raw_us>,<latency_us>,<baseline>,<peak>
T,<trial>,timeout
# run end ok=248 timeout=2
```

`raw_us` is the time from the stimulus to detection. `latency_us` is `raw_us` minus the
offset. `baseline` and `peak` are in ADC counts (12-bit, 0–4095).

### Parameters (`set`)

| Param | Default | Meaning |
|---|---|---|
| `mode` | `rise` | `rise`: trigger on a rise above the dark baseline. `half`: trigger at 50 % between the `cal` dark and bright levels |
| `win_us` | 1000 | Max-filter window. Must be longer than the screen's dark PWM off-time (see Detection) |
| `delta` | 40 | Minimum rise above the baseline, in counts |
| `k` | 6 | Noise multiplier: the rise must also exceed k × noise |
| `hold_us` | 300 | The light must still be there this long after the crossing |
| `bridge_us` | 10000 | Longest dark gap allowed inside one detection (covers PWM down to ~100 Hz) |
| `baseline_ms` | 50 | Baseline window before the stimulus |
| `dark`, `bright` | from `cal` | Levels for `half` mode |
| `gap_min_ms`, `gap_max_ms` | 400, 900 | Random dark interval before each trial (uniform) |
| `timeout_ms` | 300 | Trial gives up if nothing is detected within this time |
| `post_ms` | 20 | Sampling continues this long after detection, to find the peak |
| `stream_ms` | 20 | Block length for `stream on` |

Parameters reset to defaults on reboot, except the offset. Every run header echoes them, so
each recorded file records the settings it was made with.

## Detection

The ADC is read in a tight loop on core 1, and every sample is timestamped (aim: ≥10 kHz;
`info` reports the actual rate). Each trial:

1. LED off, then wait a **random 400–900 ms**. A fixed interval would lock the samples to the
   camera's and display's frame timing and bias the result.
2. **Baseline:** over the last 50 ms before the stimulus, take the median of the
   max-filtered signal, and estimate the noise as 1.4826 × MAD.
3. LED on, timestamp `t0`.
4. **Trigger** on the first sample where the max-filtered signal exceeds
   `baseline + max(delta, k × noise)` (`rise` mode) or `(dark + bright) / 2` (`half` mode).
   The trigger counts only if the light is still there `hold_us` later, with no dark gap
   longer than `bridge_us` in between. A single-sample spike fails that test and is ignored.
5. LED off, and the result line is printed.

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
```

- `record` writes a CSV whose `#` header holds the label, date, firmware info and every
  parameter, then saves a PNG next to it. Ctrl-C stops the run after the current trial and
  keeps what was recorded. `--set win_us=5000` (repeatable) changes parameters first.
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
3. **Cal:** with the sensor on the goggle and the camera looking at the LED, run `cal`. Swing
   should be at least 200 counts with the bright level below 3900. Change R_load if `cal`
   warns.
4. **Zero test:** hold the sensor directly against the stimulus LED (no camera or goggles),
   then `zero 50` (or `record --zero`). The median should be **under 0.2 ms**. That residual
   is the tester's own delay, and `zero` stores its mean as the offset, which is subtracted
   from later `latency_us` values. Results well above 0.2 ms point to a wiring or detection
   problem.
5. **Trace a real trial:** `trace` (or `latency.py trace`) and look at the plot: a flat dark
   baseline, then a clear rise at the detected time. If the dark level pulses, raise
   `win_us`.
6. **Measure:** `run 250` (or `record --n 250`).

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
cd host && python -m pytest           # host tool tests
```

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
