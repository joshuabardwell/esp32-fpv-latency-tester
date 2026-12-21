// Detector tests on synthetic signals. Run on the PC with `pio test -e native`
// (or on a connected board with `pio test -e esp32dev`).
#include <unity.h>

#include <cmath>
#include <cstdint>
#include <functional>
#include <random>

#include "detector.h"

using lat::Detector;
using lat::DetectorParams;
using lat::Mode;

namespace {

constexpr int64_t DT = 50;           // 20 kHz sampling
constexpr int64_t T_ARM = 200000;    // stimulus at 200 ms
constexpr uint16_t DARK = 300;
constexpr uint16_t BRIGHT = 2500;
constexpr int64_t NONE = -1;

using Signal = std::function<double(int64_t)>;

uint16_t clampAdc(double v) {
  if (v < 0) return 0;
  if (v > 4095) return 4095;
  return static_cast<uint16_t>(std::lround(v));
}

// Feeds `signal` from t=0 to T_ARM, arms, then feeds until t_end.
// Returns the reported trigger time, or NONE.
int64_t runTrial(Detector &d, const Signal &signal, int64_t t_end, int64_t t_arm = T_ARM) {
  d.reset();
  int64_t t = 0;
  for (; t < t_arm; t += DT) d.push(t, clampAdc(signal(t)));
  d.arm(t_arm);
  for (; t < t_end; t += DT) {
    d.push(t, clampAdc(signal(t)));
    if (d.triggered()) return d.triggerTime();
  }
  return NONE;
}

// First sample time >= t on the sampling grid.
int64_t nextSample(double t) { return static_cast<int64_t>(std::ceil(t / DT)) * DT; }

// PWM gate: true during the on-phase.
bool pwmOn(int64_t t, double period_us, double duty, double phase_us) {
  double x = std::fmod(static_cast<double>(t) + phase_us, period_us);
  return x < duty * period_us;
}

}  // namespace

void setUp() {}
void tearDown() {}

// ------------------------------------------------------------------ helpers

void test_max_filter_window() {
  lat::MaxFilter f(64);
  f.setWindow(1000);
  TEST_ASSERT_EQUAL_UINT16(10, f.push(0, 10));
  TEST_ASSERT_EQUAL_UINT16(50, f.push(100, 50));
  TEST_ASSERT_EQUAL_UINT16(50, f.push(500, 20));
  TEST_ASSERT_EQUAL_UINT16(50, f.push(1099, 5));   // 100 still inside (t - 1000, t]
  TEST_ASSERT_EQUAL_UINT16(20, f.push(1100, 5));   // 100 just left the window
  TEST_ASSERT_EQUAL_UINT16(5, f.push(1600, 1));    // 500 left too
}

void test_robust_stats() {
  std::vector<uint16_t> v = {100, 102, 98, 101, 99, 100, 4000};
  lat::RobustStats s = lat::robustStats(v);
  TEST_ASSERT_EQUAL_UINT16(100, s.median);
  TEST_ASSERT_FLOAT_WITHIN(0.01f, 1.4826f, s.sigma);  // MAD = 1; the outlier is ignored
}

void test_baseline_uses_only_last_window() {
  // Bright until 100 ms, then dark; the 50 ms window before the stimulus sees only dark.
  Detector d;
  Signal s = [](int64_t t) { return t < 100000 ? 3000.0 : DARK; };
  runTrial(d, s, T_ARM + 1000);
  TEST_ASSERT_EQUAL_UINT16(DARK, d.baseline());
  TEST_ASSERT_EQUAL_UINT16(DARK + 40, d.threshold());
  TEST_ASSERT_UINT32_WITHIN(2, 1000, d.baselineSamples());
}

// ------------------------------------------------------------- spec §6 cases

void test_clean_step_within_one_sample() {
  Detector d;
  const double step = T_ARM + 25010.0;  // 25.01 ms latency, off the sample grid
  Signal s = [&](int64_t t) { return t >= step ? BRIGHT : DARK; };
  int64_t got = runTrial(d, s, T_ARM + 300000);
  TEST_ASSERT_NOT_EQUAL(NONE, got);
  TEST_ASSERT_TRUE(got >= step);
  TEST_ASSERT_TRUE(got <= step + DT);
  TEST_ASSERT_EQUAL_INT64(nextSample(step) - T_ARM, d.latencyUs());
  TEST_ASSERT_EQUAL_UINT16(BRIGHT, d.peak());
}

void test_noisy_step_detected_within_200us() {
  std::mt19937 rng(1234);
  std::normal_distribution<double> noise(0.0, 10.0);
  Detector d;
  for (int trial = 0; trial < 50; ++trial) {
    const double step = T_ARM + 20000.0 + trial * 517.0;
    Signal s = [&](int64_t t) { return (t >= step ? BRIGHT : DARK) + noise(rng); };
    int64_t got = runTrial(d, s, T_ARM + 300000);
    TEST_ASSERT_NOT_EQUAL(NONE, got);
    TEST_ASSERT_INT64_WITHIN(200, static_cast<int64_t>(step), got);
  }
}

void test_noise_no_false_trigger_in_10s_dark() {
  std::mt19937 rng(42);
  std::normal_distribution<double> noise(0.0, 10.0);
  Detector d;
  Signal s = [&](int64_t) { return DARK + noise(rng); };
  int64_t got = runTrial(d, s, T_ARM + 10000000);
  TEST_ASSERT_EQUAL_INT64(NONE, got);
  TEST_ASSERT_TRUE(d.noise() > 0.0f);
}

// Bright level PWM-modulated (OLED / backlight dimming), dark level black.
// Expect the first on-phase sample at or after the step, for every phase,
// except that despike drops a one-sample on-phase tail: the first on sample
// must have an on sample after it.
void checkPwm(double freq_hz, double duty) {
  const double period = 1e6 / freq_hz;
  Detector d;
  for (int i = 0; i < 40; ++i) {
    const double phase = period * i / 40.0;
    const double step = T_ARM + 30000.0 + 13.0 * i;
    Signal s = [&](int64_t t) {
      return (t >= step && pwmOn(t, period, duty, phase)) ? BRIGHT : DARK;
    };
    int64_t expected = nextSample(step);
    while (!(pwmOn(expected, period, duty, phase) && pwmOn(expected + DT, period, duty, phase)))
      expected += DT;
    int64_t got = runTrial(d, s, T_ARM + 300000);
    TEST_ASSERT_EQUAL_INT64(expected, got);
    TEST_ASSERT_TRUE(got - step <= period);
  }
}

void test_pwm_240hz_30pct() { checkPwm(240.0, 0.30); }
void test_pwm_1khz_30pct() { checkPwm(1000.0, 0.30); }

// LCD with backlight PWM: the dark level pulses too. A max-filter window
// longer than the dark off-time keeps the baseline at the top of the dark
// pulses, so they do not trigger.
void test_pwm_dark_level_with_long_window() {
  const double period = 1e6 / 240.0;
  DetectorParams p;
  p.win_us = 5000;
  Detector d;
  d.setParams(p);
  const double step = T_ARM + 40000.0;
  Signal s = [&](int64_t t) {
    if (!pwmOn(t, period, 0.3, 0.0)) return static_cast<double>(DARK);
    return t >= step ? 2500.0 : 450.0;
  };
  int64_t expected = nextSample(step);
  while (!pwmOn(expected, period, 0.3, 0.0)) expected += DT;
  TEST_ASSERT_EQUAL_INT64(expected, runTrial(d, s, T_ARM + 300000));
  TEST_ASSERT_EQUAL_UINT16(450, d.baseline());
}

void test_single_spike_ignored() {
  Detector d;
  const int64_t spike = T_ARM + 10000;
  Signal s = [&](int64_t t) { return t == spike ? 3500.0 : DARK; };
  TEST_ASSERT_EQUAL_INT64(NONE, runTrial(d, s, T_ARM + 300000));
}

void test_spike_then_real_step() {
  Detector d;
  const int64_t spike = T_ARM + 10000;
  const double step = T_ARM + 45000.0;
  Signal s = [&](int64_t t) {
    if (t == spike) return 3500.0;
    return t >= step ? static_cast<double>(BRIGHT) : static_cast<double>(DARK);
  };
  TEST_ASSERT_EQUAL_INT64(nextSample(step), runTrial(d, s, T_ARM + 300000));
}

// HDZero Goggles 2 case: a one-sample glitch a few ms before the real rise.
// Without despike the glitch starts a candidate, the rise confirms it within
// bridge_us, and the glitch time is reported.
Signal glitchThenStep(int64_t glitch, double step) {
  return [glitch, step](int64_t t) {
    if (t == glitch) return 240.0 + DARK;
    return t >= step ? static_cast<double>(BRIGHT) : static_cast<double>(DARK);
  };
}

void test_glitch_before_step_ignored() {
  Detector d;
  const double step = T_ARM + 6020.0;
  for (int64_t glitch : {T_ARM, T_ARM + DT, T_ARM + 1000, T_ARM + 5900}) {
    TEST_ASSERT_EQUAL_INT64(nextSample(step), runTrial(d, glitchThenStep(glitch, step), T_ARM + 300000));
  }
}

void test_glitch_before_step_without_despike_is_reported() {
  DetectorParams p;
  p.despike = false;
  Detector d;
  d.setParams(p);
  const int64_t glitch = T_ARM + 1000;
  TEST_ASSERT_EQUAL_INT64(glitch, runTrial(d, glitchThenStep(glitch, T_ARM + 6020.0), T_ARM + 300000));
}

// A one-sample dropout right after the rise must not move the reported time.
void test_dropout_after_step_ignored() {
  Detector d;
  const double step = T_ARM + 8010.0;
  const int64_t drop = nextSample(step) + 2 * DT;
  Signal s = [&](int64_t t) {
    if (t == drop) return static_cast<double>(DARK);
    return t >= step ? static_cast<double>(BRIGHT) : static_cast<double>(DARK);
  };
  TEST_ASSERT_EQUAL_INT64(nextSample(step), runTrial(d, s, T_ARM + 300000));
}

// A stimulus right at the first post-arm sample still reports 0 latency: the
// despike lag must not drop or shift it.
void test_step_at_arm_reports_zero() {
  Detector d;
  Signal s = [](int64_t t) { return t >= T_ARM ? static_cast<double>(BRIGHT) : static_cast<double>(DARK); };
  TEST_ASSERT_EQUAL_INT64(T_ARM, runTrial(d, s, T_ARM + 300000));
  TEST_ASSERT_EQUAL_INT64(0, d.latencyUs());
}

// LCD-like 5 ms linear rise from dark to 3000.
Signal ramp(double step) {
  return [step](int64_t t) {
    if (t < step) return static_cast<double>(DARK);
    double x = (t - step) / 5000.0;
    if (x > 1) x = 1;
    return DARK + x * (3000 - DARK);
  };
}

void test_slow_ramp_rise_mode_triggers_early() {
  Detector d;
  const double step = T_ARM + 30000.0;
  int64_t got = runTrial(d, ramp(step), T_ARM + 300000);
  TEST_ASSERT_NOT_EQUAL(NONE, got);
  TEST_ASSERT_TRUE(got >= step);
  TEST_ASSERT_TRUE(got - step <= 300);  // threshold 40 counts up a 2700-count, 5 ms ramp
}

void test_slow_ramp_half_mode_triggers_at_midpoint() {
  DetectorParams p;
  p.mode = Mode::Half;
  p.dark = DARK;
  p.bright = 3000;
  Detector d;
  d.setParams(p);
  const double step = T_ARM + 30000.0;
  int64_t got = runTrial(d, ramp(step), T_ARM + 300000);
  TEST_ASSERT_EQUAL_UINT16(1650, d.threshold());
  TEST_ASSERT_INT64_WITHIN(200, static_cast<int64_t>(step + 2500), got);
}

void test_half_mode_without_cal_falls_back_to_rise() {
  DetectorParams p;
  p.mode = Mode::Half;  // dark == bright == 0: not calibrated
  Detector d;
  d.setParams(p);
  Signal s = [](int64_t) { return static_cast<double>(DARK); };
  runTrial(d, s, T_ARM + 1000);
  TEST_ASSERT_EQUAL_UINT16(DARK + 40, d.threshold());
}

void test_large_noise_raises_threshold() {
  std::mt19937 rng(7);
  std::normal_distribution<double> noise(0.0, 40.0);
  Detector d;
  Signal s = [&](int64_t) { return 1000 + noise(rng); };
  runTrial(d, s, T_ARM + 1000);
  // k * noise must dominate delta (40) here.
  TEST_ASSERT_TRUE(d.threshold() > d.baseline() + 40);
  TEST_ASSERT_UINT16_WITHIN(1, d.baseline() + static_cast<uint16_t>(std::ceil(6.0f * d.noise())),
                            d.threshold());
}

void test_hold_zero_triggers_on_first_sample() {
  DetectorParams p;
  p.hold_us = 0;
  Detector d;
  d.setParams(p);
  const double step = T_ARM + 12345.0;
  Signal s = [&](int64_t t) { return t >= step ? BRIGHT : DARK; };
  TEST_ASSERT_EQUAL_INT64(nextSample(step), runTrial(d, s, T_ARM + 300000));
}

int runAllTests() {
  UNITY_BEGIN();
  RUN_TEST(test_max_filter_window);
  RUN_TEST(test_robust_stats);
  RUN_TEST(test_baseline_uses_only_last_window);
  RUN_TEST(test_clean_step_within_one_sample);
  RUN_TEST(test_noisy_step_detected_within_200us);
  RUN_TEST(test_noise_no_false_trigger_in_10s_dark);
  RUN_TEST(test_pwm_240hz_30pct);
  RUN_TEST(test_pwm_1khz_30pct);
  RUN_TEST(test_pwm_dark_level_with_long_window);
  RUN_TEST(test_single_spike_ignored);
  RUN_TEST(test_spike_then_real_step);
  RUN_TEST(test_glitch_before_step_ignored);
  RUN_TEST(test_glitch_before_step_without_despike_is_reported);
  RUN_TEST(test_dropout_after_step_ignored);
  RUN_TEST(test_step_at_arm_reports_zero);
  RUN_TEST(test_slow_ramp_rise_mode_triggers_early);
  RUN_TEST(test_slow_ramp_half_mode_triggers_at_midpoint);
  RUN_TEST(test_half_mode_without_cal_falls_back_to_rise);
  RUN_TEST(test_large_noise_raises_threshold);
  RUN_TEST(test_hold_zero_triggers_on_first_sample);
  return UNITY_END();
}

#ifdef ARDUINO
#include <Arduino.h>
void setup() {
  delay(2000);  // let the serial monitor attach
  runAllTests();
}
void loop() {}
#else
int main() { return runAllTests(); }
#endif
