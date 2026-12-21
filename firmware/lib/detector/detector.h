// Brightness-rise detector for glass-to-glass latency trials.
//
// Pure C++ (no Arduino), so the same code runs on the ESP32 and in the native
// unit tests. Feed it every ADC sample with push(); call arm() at the moment
// the stimulus LED turns on; poll triggered().
//
// Signal path, per sample:
//   0. Despike (on by default): centered median of 3 raw samples, stamped with
//      the middle sample's time. Removes single-sample ADC / pickup glitches,
//      which otherwise start a candidate that the real rise then confirms
//      (HDZero Goggles 2 traces show glitches of up to ~240 counts, all one
//      sample wide). A step passes on its first
//      bright sample, so no delay is added. Costs one sample of processing
//      lag, and a PWM on-phase only one sample long is lost.
//   1. Max filter: running maximum over the last win_us. Flattens OLED / LCD
//      backlight PWM and scanning pulses into an envelope.
//   2. Baseline (computed once, at arm()): median of the filtered signal over
//      the last baseline_us before the stimulus, plus a noise estimate
//      (1.4826 x MAD, i.e. sigma for Gaussian noise).
//   3. Threshold:
//        rise mode: baseline + max(delta, k * noise)
//        half mode: (dark + bright) / 2 from `cal` (DispLagBox / IDMS style)
//   4. Trigger: the first sample where the filtered signal goes above the
//      threshold starts a candidate. The candidate is confirmed (sustained)
//      when a (despiked) sample is still above the threshold at least hold_us
//      later. It is dropped if no sample is above the threshold for bridge_us,
//      which must be longer than the display's PWM off-time (240 Hz at 30 %
//      duty is dark for 2.9 ms; the 10 ms default covers PWM down to ~100 Hz).
//      A lone spike has nothing after it, so its candidate expires; a spike
//      less than bridge_us before the real rise would be confirmed by it,
//      which is why step 0 exists.
//
// Reported time: the timestamp of the candidate, i.e. the first sample of the
// sustained crossing. A trailing max filter passes a rising edge through on
// the same sample (filtered > threshold exactly when that raw sample is), so
// it adds no delay to the reported time; it only delays the falling edge,
// which is never measured. No group-delay correction is applied.
//
// What the max filter is for: the baseline. On a display whose dark level is
// PWM-modulated, the filtered baseline sits at the top of the dark pulses, so
// they do not cross the threshold. win_us must be longer than the dark PWM
// off-time for this to work (check with `trace` on a new display).
#pragma once

#include <stddef.h>
#include <stdint.h>

#include <vector>

namespace lat {

enum class Mode : uint8_t { Rise = 0, Half = 1 };

const char *modeName(Mode m);

struct DetectorParams {
  uint32_t win_us = 1000;       // max-filter window
  uint16_t delta = 40;          // minimum rise above baseline, ADC counts (12-bit)
  float k = 6.0f;               // noise multiplier for the rise threshold
  uint32_t hold_us = 300;       // crossing must be confirmed this long after it starts
  uint32_t bridge_us = 10000;   // longest gap between above-threshold samples within a candidate
  uint32_t baseline_us = 50000; // baseline window before the stimulus
  bool despike = true;          // median-of-3 on raw samples before everything else
  Mode mode = Mode::Rise;
  uint16_t dark = 0;            // half mode levels, from `cal` (filtered medians)
  uint16_t bright = 0;
};

// Running maximum over a sliding time window (monotonic deque in a ring buffer).
class MaxFilter {
 public:
  explicit MaxFilter(size_t capacity = 1024);
  void reset();
  void setWindow(uint32_t win_us) { win_us_ = win_us; }
  // Adds a sample and returns the maximum over (t_us - win_us, t_us].
  uint16_t push(int64_t t_us, uint16_t v);

 private:
  struct Entry {
    int64_t t;
    uint16_t v;
  };
  std::vector<Entry> buf_;
  size_t head_ = 0;  // index of the oldest entry
  size_t size_ = 0;
  uint32_t win_us_ = 1000;
};

// Median and sigma (1.4826 x MAD) of a set of values. Reorders `values`.
struct RobustStats {
  uint16_t median = 0;
  float sigma = 0.0f;
};
RobustStats robustStats(std::vector<uint16_t> &values);

class Detector {
 public:
  enum class State : uint8_t { Pre, Armed, Triggered };

  // baseline_capacity: max samples kept for the baseline window
  // (50 ms at 80 kHz = 4000). window_capacity: max samples inside win_us.
  explicit Detector(size_t baseline_capacity = 4096, size_t window_capacity = 1024);

  void setParams(const DetectorParams &p);
  const DetectorParams &params() const { return p_; }

  // Starts a new trial: clears the filter, baseline history and results.
  void reset();

  // Adds one raw sample. Returns the latest max-filtered value. With despike
  // on, each sample is processed one push later (it needs its successor), and
  // the first sample after reset() is only used as a neighbour.
  uint16_t push(int64_t t_us, uint16_t adc);

  // Stimulus turned on at t0_us: fixes baseline, noise and threshold from the
  // samples already pushed. Later samples are tested against the threshold.
  void arm(int64_t t0_us);

  State state() const { return state_; }
  bool triggered() const { return state_ == State::Triggered; }

  // Valid after arm():
  int64_t t0() const { return t0_; }
  uint16_t baseline() const { return baseline_; }
  float noise() const { return noise_; }
  uint16_t threshold() const { return threshold_; }
  uint16_t peak() const { return peak_; }        // max filtered value since arm()
  size_t baselineSamples() const { return baseline_n_; }
  // Valid when triggered():
  int64_t triggerTime() const { return trigger_t_; }
  int64_t latencyUs() const { return trigger_t_ - t0_; }

 private:
  // One (despiked) sample through the max filter, baseline and trigger logic.
  uint16_t process(int64_t t_us, uint16_t v);

  DetectorParams p_;
  MaxFilter filter_;

  // Last three raw samples for the despike median, oldest first.
  int64_t med_t_[3] = {0, 0, 0};
  uint16_t med_v_[3] = {0, 0, 0};
  size_t med_n_ = 0;
  uint16_t last_f_ = 0;

  // Pre-arm history of (t, filtered) for the baseline, as a ring buffer.
  std::vector<int64_t> hist_t_;
  std::vector<uint16_t> hist_v_;
  size_t hist_head_ = 0;
  size_t hist_size_ = 0;
  std::vector<uint16_t> scratch_;

  State state_ = State::Pre;
  int64_t t0_ = 0;
  uint16_t baseline_ = 0;
  float noise_ = 0.0f;
  uint16_t threshold_ = 0;
  uint16_t peak_ = 0;
  size_t baseline_n_ = 0;
  bool candidate_ = false;
  int64_t candidate_t_ = 0;
  int64_t last_above_t_ = 0;
  int64_t trigger_t_ = 0;
};

}  // namespace lat
