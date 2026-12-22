// Hardware and timing configuration. Detector defaults live in lib/detector/detector.h.
#pragma once

#include <stdint.h>

#define FW_VERSION "0.2.0"

// ---------------------------------------------------------------------------
// Wiring (see README.md)
//
//   Stimulus:  GPIO19 -- 100-220 ohm -- LED anode;  LED cathode -- GND
//
//   Sensor:    3V3 -- BPW34 cathode
//              BPW34 anode --+-- GPIO34 (ADC1_CH6)
//                            +-- R_load -- BIAS
//   Bias:      3V3 -- 10k -- BIAS -- 1k -- GND   (~0.3 V: lifts dark above the
//              ~0.14 V the ADC reads as 0)
//
// The photodiode is reverse-biased: photocurrent x R_load = voltage at GPIO34,
// so a brighter screen reads higher. R_load is a hardware choice, not a setting:
//   2M    default for goggles (two 1M in series); 500k read 0 through a G3 eyepiece
//   smaller (1M, 470k)   if the bright level saturates (> 3900), e.g. on a monitor
// Larger R_load also slows the sensor (RC with the BPW34's capacitance). At 2M
// with the LED dimmed to goggle level, the first sample (~25 us) already read 304
// counts, well past the 40-count threshold; the zero test matched 500k (21 us).
// ---------------------------------------------------------------------------
constexpr int PIN_STIMULUS = 19;
constexpr int PIN_SENSOR = 34;          // Must stay on ADC1 (ADC2 conflicts with Wi-Fi).
constexpr int SENSOR_ADC1_CHANNEL = 6;  // GPIO34 = ADC1_CH6; change both together
constexpr const char *SENSOR_ADC = "ADC1_CH6";
constexpr const char *R_LOAD_NOTE = "2M";  // what the README wiring assumes; edit if you change it

// 921600 so a run can send every trial's raw samples (~16 KB of text each) in ~0.2 s.
constexpr uint32_t SERIAL_BAUD = 921600;

// `set led_duty` dims the stimulus with PWM (8-bit, so 255 is the top of the range,
// and 255 means plain fully-on). 250 kHz = 4 us per pulse, far shorter than the
// sensor's RC time constant, so the sensor sees a steady level.
constexpr uint8_t LED_PWM_CHANNEL = 0;
constexpr uint32_t LED_PWM_HZ = 250000;

// Trial runner defaults (all settable with `set`)
constexpr uint32_t DEFAULT_TRIALS = 250;
constexpr uint32_t DEFAULT_GAP_MIN_MS = 400;   // random dark interval before each trial,
constexpr uint32_t DEFAULT_GAP_MAX_MS = 900;   // uniform in [min, max]
constexpr uint32_t DEFAULT_TIMEOUT_MS = 300;   // give up if no rise this long after stimulus
constexpr uint32_t DEFAULT_POST_MS = 20;       // keep sampling after the trigger to find the peak
constexpr uint32_t DEFAULT_STREAM_MS = 20;     // `stream on` block length

// `cal`
constexpr uint32_t CAL_MEASURE_MS = 500;
constexpr uint32_t CAL_SETTLE_MS = 300;        // after switching the stimulus, before measuring
constexpr uint16_t CAL_MIN_SWING = 200;
constexpr uint16_t CAL_SATURATION = 3900;

// `trace`
constexpr uint32_t TRACE_PRE_MS = 50;
constexpr uint32_t TRACE_POST_MS = 100;
constexpr uint32_t TRACE_MAX_SAMPLES = 12000;  // 72 KB; enough for 150 ms at up to 80 kHz

// `run` / `zero` raw samples (`set raw 1`, the default): each trial's samples from
// RAW_PRE_MS before the stimulus to the end of the trial (trigger + post_ms, or
// the timeout) follow its result line, for processing on the host. Uses the
// trace ring buffer: 12000 samples hold 100 ms + 300 ms at 23 kHz.
constexpr uint32_t RAW_PRE_MS = 100;
