// Hardware and timing configuration. Detector defaults live in lib/detector/detector.h.
#pragma once

#include <stdint.h>

#define FW_VERSION "0.1.0"

// ---------------------------------------------------------------------------
// Wiring (see README.md)
//
//   Stimulus:  GPIO19 -- 100-220 ohm -- LED anode;  LED cathode -- GND
//
//   Sensor:    3V3 -- BPW34 cathode
//              BPW34 anode --+-- GPIO34 (ADC1_CH6)
//                            +-- R_load -- GND
//
// The photodiode is reverse-biased: photocurrent x R_load = voltage at GPIO34,
// so a brighter screen reads higher. R_load is a hardware choice, not a setting:
//   100k  default
//   larger (220k, 470k)  more swing on a dim screen; `cal` warns if swing < 200
//   smaller (47k)        if `cal` reports the bright level saturating (> 3900)
// Larger R_load also slows the sensor (RC with the BPW34's ~70 pF): 470k is
// still ~33 us, far below a 1 ms latency bin.
// ---------------------------------------------------------------------------
constexpr int PIN_STIMULUS = 19;
constexpr int PIN_SENSOR = 34;          // Must stay on ADC1 (ADC2 conflicts with Wi-Fi).
constexpr int SENSOR_ADC1_CHANNEL = 6;  // GPIO34 = ADC1_CH6; change both together
constexpr const char *SENSOR_ADC = "ADC1_CH6";
constexpr const char *R_LOAD_NOTE = "100k";  // what the README wiring assumes; edit if you change it

constexpr uint32_t SERIAL_BAUD = 115200;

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
