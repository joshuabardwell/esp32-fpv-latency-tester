// ESP32 glass-to-glass latency tester.
//
// Two tasks:
//   sampler  (core 1, high priority): reads the photodiode ADC in a tight loop,
//            timestamps every sample, drives the stimulus LED and runs the
//            detector. Executes one request (trial, trace, cal, rate) at a time.
//   console  (core 0): serial command parser. Sends requests to the sampler,
//            prints results. All serial output comes from here.
//
// Serial protocol and output format: see README.md.
#include <Arduino.h>
#include <Preferences.h>
#include <WiFi.h>

#include "config.h"
#include "detector.h"
#include "rawblock.h"
#include "driver/adc.h"
#include "esp_system.h"
#include "esp_timer.h"

// ===================================================================== shared

enum class ReqKind : uint8_t { Trial, Trace, Cal, Rate };

struct Request {
  ReqKind kind;
  lat::DetectorParams det;
  uint32_t gap_us;      // dark interval before the stimulus
  uint32_t timeout_us;  // trial: give up this long after the stimulus
  uint32_t post_us;     // trial: keep sampling this long after the trigger
  // sample ring buffer for trace / raw (owned by the console; null = don't record)
  uint16_t *tr_adc;
  uint32_t *tr_t;
  uint32_t tr_cap;
};

struct Level {
  uint16_t median;   // of the max-filtered signal
  uint16_t raw_min;
  uint16_t raw_max;
  float raw_sd;
  uint32_t n;
};

struct Result {
  ReqKind kind;
  // trial / trace
  bool triggered;
  int32_t raw_us;  // trigger time - stimulus time
  int32_t arm_us;  // detector arm time - stimulus time (<= 0)
  uint16_t baseline;
  uint16_t threshold;
  uint16_t peak;
  float noise;
  uint32_t baseline_n;
  uint32_t samples;      // samples taken after the stimulus (trial) / during measurement (rate)
  int64_t elapsed_us;    // matching duration
  // trace
  uint32_t t0;           // low 32 bits of the stimulus timestamp
  uint32_t tr_head;      // oldest entry in the ring
  uint32_t tr_n;
  // cal
  Level dark;
  Level bright;
};

struct StreamBlock {
  uint32_t t_ms;
  uint16_t mean;
  uint16_t min;
  uint16_t max;
};

static QueueHandle_t g_req_q;
static QueueHandle_t g_res_q;
static QueueHandle_t g_stream_q;
static volatile bool g_streaming = false;
static volatile uint32_t g_stream_ms = DEFAULT_STREAM_MS;

// ==================================================================== sampler

static lat::Detector g_det(2048, 1024);  // baseline: 50 ms at up to 40 kHz
static uint32_t g_hist[4096];            // cal histogram

// Stimulus brightness. 255 = fully on through a plain pin write (the default).
// Below 255 the pin is handed to the LEDC PWM block at LED_PWM_HZ; the
// photodiode's RC time constant (~0.1 ms at 2M) smooths the pulses into a
// steady level. Used to match the zero test's light level to a dim screen.
static volatile uint8_t g_led_duty = 255;
static bool g_led_pwm = false;

static inline void stimulus(bool on) {
  if (g_led_pwm) {
    ledcWrite(LED_PWM_CHANNEL, on ? g_led_duty : 0);
  } else {
    digitalWrite(PIN_STIMULUS, on ? HIGH : LOW);
  }
}

// Console only, while the sampler is idle.
static void setLedDuty(uint8_t duty) {
  if (duty < 255 && !g_led_pwm) {
    digitalWrite(PIN_STIMULUS, LOW);
    ledcAttachPin(PIN_STIMULUS, LED_PWM_CHANNEL);
    ledcWrite(LED_PWM_CHANNEL, 0);
    g_led_pwm = true;
  } else if (duty == 255 && g_led_pwm) {
    ledcWrite(LED_PWM_CHANNEL, 0);
    ledcDetachPin(PIN_STIMULUS);
    pinMode(PIN_STIMULUS, OUTPUT);
    digitalWrite(PIN_STIMULUS, LOW);
    g_led_pwm = false;
  }
  g_led_duty = duty;
}

// One ADC read, timestamped at the midpoint of the conversion call.
static inline int64_t sample(uint16_t &v) {
  int64_t a = esp_timer_get_time();
  v = static_cast<uint16_t>(adc1_get_raw(static_cast<adc1_channel_t>(SENSOR_ADC1_CHANNEL)));
  int64_t b = esp_timer_get_time();
  return (a + b) / 2;
}

static void doTrialOrTrace(const Request &r, Result &res) {
  const bool trace = r.kind == ReqKind::Trace;
  uint32_t tr_head = 0, tr_n = 0;
  auto record = [&](int64_t t, uint16_t v) {
    if (!r.tr_adc) return;
    uint32_t idx;
    if (tr_n < r.tr_cap) {
      idx = (tr_head + tr_n) % r.tr_cap;
      ++tr_n;
    } else {
      idx = tr_head;
      tr_head = (tr_head + 1) % r.tr_cap;
    }
    r.tr_adc[idx] = v;
    r.tr_t[idx] = static_cast<uint32_t>(t);
  };

  g_det.setParams(r.det);
  g_det.reset();
  stimulus(false);

  // Dark interval: builds the baseline history.
  uint16_t v;
  int64_t start = esp_timer_get_time();
  for (;;) {
    int64_t t = sample(v);
    g_det.push(t, v);
    record(t, v);
    if (t - start >= static_cast<int64_t>(r.gap_us)) break;
  }

  // Baseline from the samples so far, then light the LED. No sample is taken
  // between arm() and the stimulus, so t0 below is the reference.
  g_det.arm(esp_timer_get_time());
  stimulus(true);
  const int64_t t0 = esp_timer_get_time();

  const int64_t trace_end = t0 + static_cast<int64_t>(TRACE_POST_MS) * 1000;
  uint32_t n = 0;
  int64_t t = t0;
  for (;;) {
    t = sample(v);
    g_det.push(t, v);
    record(t, v);
    ++n;
    if (trace) {
      if (t >= trace_end) break;
    } else if (g_det.triggered()) {
      if (t - g_det.triggerTime() >= static_cast<int64_t>(r.post_us)) break;
    } else if (t - t0 >= static_cast<int64_t>(r.timeout_us)) {
      break;
    }
  }
  stimulus(false);

  res.triggered = g_det.triggered();
  res.raw_us = res.triggered ? static_cast<int32_t>(g_det.triggerTime() - t0) : -1;
  res.arm_us = static_cast<int32_t>(g_det.t0() - t0);
  res.baseline = g_det.baseline();
  res.threshold = g_det.threshold();
  res.peak = g_det.peak();
  res.noise = g_det.noise();
  res.baseline_n = g_det.baselineSamples();
  res.samples = n;
  res.elapsed_us = t - t0;
  res.t0 = static_cast<uint32_t>(t0);
  res.tr_head = tr_head;
  res.tr_n = tr_n;
}

// Measures one level: settle, then max-filtered median and raw spread.
static Level measureLevel(bool on, uint32_t win_us) {
  stimulus(on);
  lat::MaxFilter f(1024);
  f.setWindow(win_us);
  uint16_t v;
  int64_t start = esp_timer_get_time();
  for (;;) {
    int64_t t = sample(v);
    f.push(t, v);
    if (t - start >= static_cast<int64_t>(CAL_SETTLE_MS) * 1000) break;
  }
  memset(g_hist, 0, sizeof(g_hist));
  Level lv{};
  lv.raw_min = 4095;
  double sum = 0, sumsq = 0;
  start = esp_timer_get_time();
  for (;;) {
    int64_t t = sample(v);
    uint16_t fv = f.push(t, v);
    g_hist[fv & 4095]++;
    sum += v;
    sumsq += static_cast<double>(v) * v;
    if (v < lv.raw_min) lv.raw_min = v;
    if (v > lv.raw_max) lv.raw_max = v;
    lv.n++;
    if (t - start >= static_cast<int64_t>(CAL_MEASURE_MS) * 1000) break;
  }
  uint32_t acc = 0;
  for (int i = 0; i < 4096; ++i) {
    acc += g_hist[i];
    if (acc * 2 >= lv.n) {
      lv.median = static_cast<uint16_t>(i);
      break;
    }
  }
  double mean = sum / lv.n;
  double var = sumsq / lv.n - mean * mean;
  lv.raw_sd = var > 0 ? static_cast<float>(sqrt(var)) : 0.0f;
  return lv;
}

static void doCal(const Request &r, Result &res) {
  res.dark = measureLevel(false, r.det.win_us);
  res.bright = measureLevel(true, r.det.win_us);
  stimulus(false);
}

// Sample rate with the detector in the loop, as during a trial.
static void doRate(const Request &r, Result &res) {
  g_det.setParams(r.det);
  g_det.reset();
  uint16_t v;
  uint32_t n = 0;
  int64_t start = esp_timer_get_time();
  int64_t t = start;
  while (t - start < 1000000) {
    t = sample(v);
    g_det.push(t, v);
    ++n;
  }
  res.samples = n;
  res.elapsed_us = t - start;
}

static void samplerTask(void *) {
  Request req;
  StreamBlock blk{};
  uint32_t blk_n = 0, blk_sum = 0;
  int64_t blk_start = 0, last_yield = esp_timer_get_time();

  for (;;) {
    if (!g_streaming) {
      blk_n = 0;
      if (xQueueReceive(g_req_q, &req, pdMS_TO_TICKS(10)) != pdTRUE) continue;
    } else {
      uint16_t v;
      int64_t t = sample(v);
      if (blk_n == 0) {
        blk_start = t;
        blk_sum = 0;
        blk.min = 4095;
        blk.max = 0;
      }
      blk_sum += v;
      if (v < blk.min) blk.min = v;
      if (v > blk.max) blk.max = v;
      ++blk_n;
      if (t - blk_start >= static_cast<int64_t>(g_stream_ms) * 1000) {
        blk.t_ms = static_cast<uint32_t>(t / 1000);
        blk.mean = static_cast<uint16_t>(blk_sum / blk_n);
        xQueueSend(g_stream_q, &blk, 0);
        blk_n = 0;
      }
      // Let core 1's idle task run now and then while streaming.
      if (t - last_yield > 100000) {
        vTaskDelay(1);
        last_yield = esp_timer_get_time();
      }
      if (xQueueReceive(g_req_q, &req, 0) != pdTRUE) continue;
      blk_n = 0;
    }

    Result res{};
    res.kind = req.kind;
    switch (req.kind) {
      case ReqKind::Trial:
      case ReqKind::Trace:
        doTrialOrTrace(req, res);
        break;
      case ReqKind::Cal:
        doCal(req, res);
        break;
      case ReqKind::Rate:
        doRate(req, res);
        break;
    }
    xQueueSend(g_res_q, &res, portMAX_DELAY);
    last_yield = esp_timer_get_time();
  }
}

// ==================================================================== console

struct Settings {
  lat::DetectorParams det;
  uint32_t gap_min_ms = DEFAULT_GAP_MIN_MS;
  uint32_t gap_max_ms = DEFAULT_GAP_MAX_MS;
  uint32_t timeout_ms = DEFAULT_TIMEOUT_MS;
  uint32_t post_ms = DEFAULT_POST_MS;
  bool raw = true;  // send each trial's raw samples during run / zero
  int32_t offset_us = 0;
};

static Settings g_set;
static Preferences g_prefs;

static Request makeRequest(ReqKind kind) {
  Request r{};
  r.kind = kind;
  r.det = g_set.det;
  uint32_t lo = g_set.gap_min_ms * 1000, hi = g_set.gap_max_ms * 1000;
  r.gap_us = lo + (hi > lo ? esp_random() % (hi - lo + 1) : 0);
  r.timeout_us = g_set.timeout_ms * 1000;
  r.post_us = g_set.post_ms * 1000;
  return r;
}

static Result execute(const Request &r) {
  xQueueSend(g_req_q, &r, portMAX_DELAY);
  Result res;
  xQueueReceive(g_res_q, &res, portMAX_DELAY);
  return res;
}

static void printParams(const char *prefix) {
  const auto &d = g_set.det;
  Serial.printf(
      "%smode=%s win_us=%lu delta=%u k=%g hold_us=%lu offset_us=%ld bridge_us=%lu despike=%d baseline_ms=%lu "
      "dark=%u bright=%u gap_ms=%lu-%lu timeout_ms=%lu post_ms=%lu stream_ms=%lu led_duty=%u raw=%d\n",
      prefix, lat::modeName(d.mode), (unsigned long)d.win_us, d.delta, d.k, (unsigned long)d.hold_us,
      (long)g_set.offset_us, (unsigned long)d.bridge_us, d.despike ? 1 : 0,
      (unsigned long)(d.baseline_us / 1000), d.dark, d.bright, (unsigned long)g_set.gap_min_ms,
      (unsigned long)g_set.gap_max_ms, (unsigned long)g_set.timeout_ms, (unsigned long)g_set.post_ms,
      (unsigned long)g_stream_ms, g_led_duty, g_set.raw ? 1 : 0);
}

static void cmdInfo() {
  Serial.printf("# info fw=%s board=esp32dev stimulus_gpio=%d sensor_gpio=%d sensor_adc=%s r_load=%s "
                "adc_bits=12 atten=12dB\n",
                FW_VERSION, PIN_STIMULUS, PIN_SENSOR, SENSOR_ADC, R_LOAD_NOTE);
  Result res = execute(makeRequest(ReqKind::Rate));
  double rate = res.samples * 1e6 / static_cast<double>(res.elapsed_us);
  Serial.printf("# info rate_hz=%.0f sample_us=%.1f\n", rate, 1e6 / rate);
  if (rate < 10000) Serial.println("# warning sample rate below 10 kHz");
  printParams("# info params ");
  Serial.println("# info end");
}

static void cmdCal() {
  Serial.println("# cal: measuring dark then bright (about 1.6 s)...");
  Result res = execute(makeRequest(ReqKind::Cal));
  const Level &d = res.dark, &b = res.bright;
  int swing = static_cast<int>(b.median) - static_cast<int>(d.median);
  Serial.printf("# cal dark=%u bright=%u swing=%d noise=%.1f dark_raw=%u-%u bright_raw=%u-%u samples=%lu\n",
                d.median, b.median, swing, d.raw_sd, d.raw_min, d.raw_max, b.raw_min, b.raw_max,
                (unsigned long)(d.n + b.n));
  if (swing < static_cast<int>(CAL_MIN_SWING))
    Serial.println("# warning swing below 200 counts: use a larger R_load (up to 2M), shield the sensor "
                   "better, or check with `trace` (auto-exposure can dim a large spot before cal measures it)");
  if (b.raw_max > CAL_SATURATION)
    Serial.println("# warning bright level saturates the ADC: use a smaller R_load (1M or 470k)");
  if (swing > 0) {
    g_set.det.dark = d.median;
    g_set.det.bright = b.median;
    Serial.printf("# cal stored dark=%u bright=%u for half mode\n", d.median, b.median);
  }
}

static bool stopRequested() {
  while (Serial.available()) {
    int c = Serial.read();
    if (c == 's' || c == 'S' || c == 0x03) return true;  // "stop" or Ctrl-C
  }
  return false;
}

static void serialSink(const char *s, size_t n, void *) { Serial.write(s, n); }

// Oldest ring index at or after `from_us` relative to the stimulus.
static uint32_t firstFrom(const Request &r, const Result &res, int32_t from_us) {
  for (uint32_t i = 0; i < res.tr_n; ++i) {
    uint32_t idx = (res.tr_head + i) % r.tr_cap;
    if (static_cast<int32_t>(r.tr_t[idx] - res.t0) >= from_us) return i;
  }
  return res.tr_n;
}

// W,<trial>,<n>,<t_first_us>,<arm_us>,<base64 samples>,<crc32 hex>  (see rawblock.h)
static void printRaw(uint32_t trial, const Request &r, const Result &res) {
  const uint32_t first = firstFrom(r, res, -static_cast<int32_t>(RAW_PRE_MS) * 1000);
  const uint32_t n = res.tr_n - first;
  const int32_t t_first =
      n ? static_cast<int32_t>(r.tr_t[(res.tr_head + first) % r.tr_cap] - res.t0) : 0;
  Serial.printf("W,%lu,%lu,%ld,%ld,", (unsigned long)trial, (unsigned long)n, (long)t_first,
                (long)res.arm_us);
  lat::RawBlockEncoder enc(serialSink, nullptr);
  for (uint32_t i = first; i < res.tr_n; ++i) {
    uint32_t idx = (res.tr_head + i) % r.tr_cap;
    enc.add(static_cast<int32_t>(r.tr_t[idx] - res.t0), r.tr_adc[idx]);
  }
  enc.finish();
  Serial.printf(",%08lx\n", (unsigned long)enc.crc());
}

static void cmdRun(uint32_t n, bool zero) {
  if (n == 0 || n > 100000) {
    Serial.println("# error n must be 1..100000");
    return;
  }
  g_streaming = false;
  uint16_t *raw_adc = nullptr;
  uint32_t *raw_t = nullptr;
  if (g_set.raw) {
    raw_adc = static_cast<uint16_t *>(malloc(sizeof(uint16_t) * TRACE_MAX_SAMPLES));
    raw_t = static_cast<uint32_t *>(malloc(sizeof(uint32_t) * TRACE_MAX_SAMPLES));
    if (!raw_adc || !raw_t) {
      Serial.println("# error not enough memory for raw samples; `set raw 0` to run without them");
      free(raw_adc);
      free(raw_t);
      return;
    }
  }
  Serial.printf("# run start n=%lu ", (unsigned long)n);
  printParams("");
  Serial.printf("# run kind=%s fw=%s\n", zero ? "zero" : "run", FW_VERSION);

  uint32_t ok = 0, timeouts = 0;
  double sum_raw = 0;
  bool aborted = false;
  for (uint32_t i = 1; i <= n; ++i) {
    if (stopRequested()) {
      aborted = true;
      break;
    }
    Request req = makeRequest(ReqKind::Trial);
    if (raw_adc) {
      req.tr_adc = raw_adc;
      req.tr_t = raw_t;
      req.tr_cap = TRACE_MAX_SAMPLES;
    }
    Result res = execute(req);
    if (res.triggered) {
      ++ok;
      sum_raw += res.raw_us;
      Serial.printf("R,%lu,%ld,%ld,%u,%u\n", (unsigned long)i, (long)res.raw_us,
                    (long)(res.raw_us - g_set.offset_us), res.baseline, res.peak);
    } else {
      ++timeouts;
      Serial.printf("T,%lu,timeout\n", (unsigned long)i);
    }
    if (raw_adc) printRaw(i, req, res);
  }
  free(raw_adc);
  free(raw_t);
  Serial.printf("# run end ok=%lu timeout=%lu%s\n", (unsigned long)ok, (unsigned long)timeouts,
                aborted ? " aborted=1" : "");
  if (zero) {
    if (ok == 0) {
      Serial.println("# zero failed: no detections, offset unchanged");
    } else {
      g_set.offset_us = static_cast<int32_t>(lround(sum_raw / ok));
      g_prefs.putInt("offset_us", g_set.offset_us);
      Serial.printf("# zero offset_us=%ld (mean of %lu, saved)\n", (long)g_set.offset_us, (unsigned long)ok);
    }
  }
}

static void cmdTrace() {
  g_streaming = false;
  Request r = makeRequest(ReqKind::Trace);
  r.tr_cap = TRACE_MAX_SAMPLES;
  r.tr_adc = static_cast<uint16_t *>(malloc(sizeof(uint16_t) * r.tr_cap));
  r.tr_t = static_cast<uint32_t *>(malloc(sizeof(uint32_t) * r.tr_cap));
  if (!r.tr_adc || !r.tr_t) {
    Serial.println("# error not enough memory for trace");
    free(r.tr_adc);
    free(r.tr_t);
    return;
  }
  Result res = execute(r);
  // Count samples from TRACE_PRE_MS before the stimulus on.
  const uint32_t first = firstFrom(r, res, -static_cast<int32_t>(TRACE_PRE_MS) * 1000);
  double rate = res.elapsed_us > 0 ? res.samples * 1e6 / static_cast<double>(res.elapsed_us) : 0;
  Serial.printf("# trace start n=%lu rate_hz=%.0f baseline=%u threshold=%u noise=%.1f ",
                (unsigned long)(res.tr_n - first), rate, res.baseline, res.threshold, res.noise);
  printParams("");
  for (uint32_t i = first; i < res.tr_n; ++i) {
    uint32_t idx = (res.tr_head + i) % r.tr_cap;
    Serial.printf("S,%ld,%u\n", (long)static_cast<int32_t>(r.tr_t[idx] - res.t0), r.tr_adc[idx]);
  }
  Serial.printf("# trace end detected_us=%ld peak=%u\n", (long)res.raw_us, res.peak);
  free(r.tr_adc);
  free(r.tr_t);
}

static bool parseU32(const char *s, uint32_t lo, uint32_t hi, uint32_t &out) {
  if (!s || !*s) return false;
  char *end;
  unsigned long v = strtoul(s, &end, 10);
  if (*end || v < lo || v > hi) return false;
  out = static_cast<uint32_t>(v);
  return true;
}

static void cmdSet(char *name, char *value) {
  auto &d = g_set.det;
  uint32_t u;
  bool ok = true;
  if (!name || !value) {
    ok = false;
  } else if (!strcmp(name, "mode")) {
    if (!strcmp(value, "rise")) {
      d.mode = lat::Mode::Rise;
    } else if (!strcmp(value, "half")) {
      d.mode = lat::Mode::Half;
      if (d.bright <= d.dark) Serial.println("# warning half mode needs `cal` first; using rise until then");
    } else {
      ok = false;
    }
  } else if (!strcmp(name, "k")) {
    char *end;
    float k = strtof(value, &end);
    ok = !*end && k >= 0 && k <= 100;
    if (ok) d.k = k;
  } else if (!strcmp(name, "win_us")) {
    ok = parseU32(value, 0, 20000, u);
    if (ok) d.win_us = u;
  } else if (!strcmp(name, "delta")) {
    ok = parseU32(value, 1, 4095, u);
    if (ok) d.delta = static_cast<uint16_t>(u);
  } else if (!strcmp(name, "hold_us")) {
    ok = parseU32(value, 0, 50000, u);
    if (ok) d.hold_us = u;
  } else if (!strcmp(name, "bridge_us")) {
    ok = parseU32(value, 0, 100000, u);
    if (ok) d.bridge_us = u;
  } else if (!strcmp(name, "despike")) {
    ok = parseU32(value, 0, 1, u);
    if (ok) d.despike = u != 0;
  } else if (!strcmp(name, "raw")) {
    ok = parseU32(value, 0, 1, u);
    if (ok) g_set.raw = u != 0;
  } else if (!strcmp(name, "baseline_ms")) {
    ok = parseU32(value, 5, 200, u);
    if (ok) d.baseline_us = u * 1000;
  } else if (!strcmp(name, "dark")) {
    ok = parseU32(value, 0, 4095, u);
    if (ok) d.dark = static_cast<uint16_t>(u);
  } else if (!strcmp(name, "bright")) {
    ok = parseU32(value, 0, 4095, u);
    if (ok) d.bright = static_cast<uint16_t>(u);
  } else if (!strcmp(name, "gap_min_ms")) {
    ok = parseU32(value, 100, 10000, u) && u <= g_set.gap_max_ms;
    if (ok) g_set.gap_min_ms = u;
  } else if (!strcmp(name, "gap_max_ms")) {
    ok = parseU32(value, 100, 10000, u) && u >= g_set.gap_min_ms;
    if (ok) g_set.gap_max_ms = u;
  } else if (!strcmp(name, "timeout_ms")) {
    ok = parseU32(value, 10, 2000, u);
    if (ok) g_set.timeout_ms = u;
  } else if (!strcmp(name, "post_ms")) {
    ok = parseU32(value, 0, 500, u);
    if (ok) g_set.post_ms = u;
  } else if (!strcmp(name, "stream_ms")) {
    ok = parseU32(value, 5, 1000, u);
    if (ok) g_stream_ms = u;
  } else if (!strcmp(name, "led_duty")) {
    ok = parseU32(value, 1, 255, u);
    if (ok) {
      const bool was_on = g_led_pwm ? ledcRead(LED_PWM_CHANNEL) > 0 : digitalRead(PIN_STIMULUS);
      setLedDuty(static_cast<uint8_t>(u));
      if (was_on) stimulus(true);  // keep `led on` lit at the new level
    }
  } else {
    ok = false;
  }
  if (!ok) {
    Serial.println("# error usage: set <param> <value>; params: mode(rise|half) win_us delta k hold_us "
                   "bridge_us despike(0|1) baseline_ms dark bright gap_min_ms gap_max_ms timeout_ms post_ms stream_ms "
                   "led_duty(1-255) raw(0|1)");
    return;
  }
  if (d.baseline_us + 50000 > g_set.gap_min_ms * 1000)
    Serial.println("# warning gap_min_ms should exceed baseline_ms + 50 so the screen is dark before the baseline");
  printParams("# set ");
}

static void cmdHelp() {
  Serial.println(
      "# commands: info | cal | run [N] | zero [N] | offset <us> | set <param> <value> | trace | "
      "stream on|off | led on|off | help.  Send 's' to stop a run.");
}

static void handleLine(char *line) {
  char *cmd = strtok(line, " \t");
  if (!cmd) return;
  char *a1 = strtok(nullptr, " \t");
  char *a2 = strtok(nullptr, " \t");
  uint32_t n;

  if (!strcmp(cmd, "info")) {
    cmdInfo();
  } else if (!strcmp(cmd, "cal")) {
    g_streaming = false;
    cmdCal();
  } else if (!strcmp(cmd, "run") || !strcmp(cmd, "zero")) {
    if (a1 && !parseU32(a1, 1, 100000, n)) {
      Serial.println("# error usage: run [N] / zero [N]");
      return;
    }
    cmdRun(a1 ? n : DEFAULT_TRIALS, cmd[0] == 'z');
  } else if (!strcmp(cmd, "offset")) {
    char *end;
    long v = a1 ? strtol(a1, &end, 10) : 0;
    if (!a1 || *end || v < -1000000 || v > 1000000) {
      Serial.println("# error usage: offset <microseconds>");
      return;
    }
    g_set.offset_us = static_cast<int32_t>(v);
    g_prefs.putInt("offset_us", g_set.offset_us);
    Serial.printf("# offset_us=%ld (saved)\n", v);
  } else if (!strcmp(cmd, "set")) {
    cmdSet(a1, a2);
  } else if (!strcmp(cmd, "trace")) {
    cmdTrace();
  } else if (!strcmp(cmd, "stream")) {
    if (a1 && !strcmp(a1, "on")) {
      g_streaming = true;
      Serial.println("# stream on: V,<t_ms>,<mean>,<min>,<max>");
    } else if (a1 && !strcmp(a1, "off")) {
      g_streaming = false;
      Serial.println("# stream off");
    } else {
      Serial.println("# error usage: stream on|off");
    }
  } else if (!strcmp(cmd, "led")) {
    // For aiming the camera and sensor. The sampler is idle between commands,
    // and every trial and `cal` switches the LED off again when it ends.
    if (a1 && !strcmp(a1, "on")) {
      stimulus(true);
      Serial.println("# led on");
    } else if (a1 && !strcmp(a1, "off")) {
      stimulus(false);
      Serial.println("# led off");
    } else {
      Serial.println("# error usage: led on|off");
    }
  } else if (!strcmp(cmd, "help") || !strcmp(cmd, "?")) {
    cmdHelp();
  } else {
    Serial.printf("# error unknown command '%s' (try help)\n", cmd);
  }
}

static void consoleTask(void *) {
  Serial.begin(SERIAL_BAUD);
  delay(200);
  Serial.println();
  cmdHelp();
  cmdInfo();
  Serial.println("# ready");

  char line[96];
  size_t len = 0;
  for (;;) {
    while (Serial.available()) {
      int c = Serial.read();
      if (c == '\r') continue;
      if (c == '\n') {
        line[len] = 0;
        len = 0;
        handleLine(line);
      } else if (len < sizeof(line) - 1) {
        line[len++] = static_cast<char>(c);
      }
    }
    StreamBlock blk;
    while (xQueueReceive(g_stream_q, &blk, 0) == pdTRUE) {
      if (g_streaming)
        Serial.printf("V,%lu,%u,%u,%u\n", (unsigned long)blk.t_ms, blk.mean, blk.min, blk.max);
    }
    vTaskDelay(pdMS_TO_TICKS(2));
  }
}

// ====================================================================== setup

void setup() {
  // Radios off: no Wi-Fi or Bluetooth during measurement (and ADC2 stays free).
  WiFi.mode(WIFI_OFF);
  btStop();

  pinMode(PIN_STIMULUS, OUTPUT);
  ledcSetup(LED_PWM_CHANNEL, LED_PWM_HZ, 8);
  stimulus(false);
  adc1_config_width(ADC_WIDTH_BIT_12);
  adc1_config_channel_atten(static_cast<adc1_channel_t>(SENSOR_ADC1_CHANNEL), ADC_ATTEN_DB_12);

  // Boot check: two blinks. If the LED stays dark, check its polarity.
  for (int i = 0; i < 2; ++i) {
    stimulus(true);
    delay(150);
    stimulus(false);
    delay(150);
  }

  g_prefs.begin("latency", false);
  g_set.offset_us = g_prefs.getInt("offset_us", 0);

  g_req_q = xQueueCreate(1, sizeof(Request));
  g_res_q = xQueueCreate(1, sizeof(Result));
  g_stream_q = xQueueCreate(16, sizeof(StreamBlock));

  xTaskCreatePinnedToCore(samplerTask, "sampler", 4096, nullptr, configMAX_PRIORITIES - 2, nullptr, 1);
  xTaskCreatePinnedToCore(consoleTask, "console", 6144, nullptr, 2, nullptr, 0);
}

// The Arduino loop task has nothing to do; it sleeps so the sampler owns core 1.
void loop() { vTaskDelay(portMAX_DELAY); }
