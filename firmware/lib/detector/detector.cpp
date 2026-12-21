#include "detector.h"

#include <algorithm>
#include <cmath>

namespace lat {

const char *modeName(Mode m) { return m == Mode::Half ? "half" : "rise"; }

// ---------------------------------------------------------------- MaxFilter

MaxFilter::MaxFilter(size_t capacity) : buf_(capacity < 2 ? 2 : capacity) {}

void MaxFilter::reset() {
  head_ = 0;
  size_ = 0;
}

uint16_t MaxFilter::push(int64_t t_us, uint16_t v) {
  const size_t cap = buf_.size();
  // Drop entries that left the window (oldest first).
  while (size_ > 0 && buf_[head_].t <= t_us - static_cast<int64_t>(win_us_)) {
    head_ = (head_ + 1) % cap;
    --size_;
  }
  // Drop entries that can never be the maximum again (newest first).
  while (size_ > 0) {
    size_t last = (head_ + size_ - 1) % cap;
    if (buf_[last].v > v) break;
    --size_;
  }
  // Full (window holds more samples than capacity): drop the oldest. The
  // filter then covers a shorter window, which only weakens PWM smoothing.
  if (size_ == cap) {
    head_ = (head_ + 1) % cap;
    --size_;
  }
  buf_[(head_ + size_) % cap] = Entry{t_us, v};
  ++size_;
  return buf_[head_].v;
}

// -------------------------------------------------------------- robustStats

RobustStats robustStats(std::vector<uint16_t> &values) {
  RobustStats s;
  if (values.empty()) return s;
  const size_t mid = values.size() / 2;
  std::nth_element(values.begin(), values.begin() + mid, values.end());
  s.median = values[mid];
  for (auto &v : values) v = static_cast<uint16_t>(v > s.median ? v - s.median : s.median - v);
  std::nth_element(values.begin(), values.begin() + mid, values.end());
  s.sigma = 1.4826f * static_cast<float>(values[mid]);
  return s;
}

// ----------------------------------------------------------------- Detector

Detector::Detector(size_t baseline_capacity, size_t window_capacity)
    : filter_(window_capacity),
      hist_t_(baseline_capacity),
      hist_v_(baseline_capacity) {
  scratch_.reserve(baseline_capacity);
  setParams(DetectorParams());
}

void Detector::setParams(const DetectorParams &p) {
  p_ = p;
  filter_.setWindow(p_.win_us);
}

void Detector::reset() {
  filter_.reset();
  med_n_ = 0;
  last_f_ = 0;
  hist_head_ = 0;
  hist_size_ = 0;
  state_ = State::Pre;
  t0_ = 0;
  baseline_ = 0;
  noise_ = 0.0f;
  threshold_ = 0;
  peak_ = 0;
  baseline_n_ = 0;
  candidate_ = false;
  candidate_t_ = 0;
  last_above_t_ = 0;
  trigger_t_ = 0;
}

static inline uint16_t median3(uint16_t a, uint16_t b, uint16_t c) {
  return std::max(std::min(a, b), std::min(std::max(a, b), c));
}

uint16_t Detector::push(int64_t t_us, uint16_t adc) {
  if (!p_.despike) return process(t_us, adc);
  if (med_n_ == 3) {
    med_t_[0] = med_t_[1];
    med_v_[0] = med_v_[1];
    med_t_[1] = med_t_[2];
    med_v_[1] = med_v_[2];
    med_n_ = 2;
  }
  med_t_[med_n_] = t_us;
  med_v_[med_n_] = adc;
  ++med_n_;
  if (med_n_ < 3) return last_f_;
  // Centered: the middle sample's time with the median of it and its neighbours.
  return process(med_t_[1], median3(med_v_[0], med_v_[1], med_v_[2]));
}

uint16_t Detector::process(int64_t t_us, uint16_t adc) {
  const uint16_t f = filter_.push(t_us, adc);
  last_f_ = f;

  if (state_ == State::Pre) {
    const size_t cap = hist_t_.size();
    size_t idx;
    if (hist_size_ < cap) {
      idx = (hist_head_ + hist_size_) % cap;
      ++hist_size_;
    } else {
      idx = hist_head_;
      hist_head_ = (hist_head_ + 1) % cap;
    }
    hist_t_[idx] = t_us;
    hist_v_[idx] = f;
    return f;
  }

  // With despike on, the first sample processed after arm() was taken before
  // the stimulus; it belongs to neither the baseline nor the response.
  if (t_us < t0_) return f;

  if (f > peak_) peak_ = f;
  if (state_ == State::Triggered) return f;

  // filtered > threshold first happens on the (despiked) sample that crosses
  // it, so testing that sample here starts the candidate on the same sample.
  if (adc > threshold_) {
    if (!candidate_) {
      candidate_ = true;
      candidate_t_ = t_us;
    }
    last_above_t_ = t_us;
    if (t_us - candidate_t_ >= static_cast<int64_t>(p_.hold_us)) {
      state_ = State::Triggered;
      trigger_t_ = candidate_t_;
    }
  } else if (candidate_ && t_us - last_above_t_ > static_cast<int64_t>(p_.bridge_us)) {
    candidate_ = false;
  }
  return f;
}

void Detector::arm(int64_t t0_us) {
  t0_ = t0_us;
  const int64_t from = t0_us - static_cast<int64_t>(p_.baseline_us);
  const size_t cap = hist_t_.size();
  scratch_.clear();
  for (size_t i = 0; i < hist_size_; ++i) {
    const size_t idx = (hist_head_ + i) % cap;
    if (hist_t_[idx] >= from && hist_t_[idx] <= t0_us) scratch_.push_back(hist_v_[idx]);
  }
  baseline_n_ = scratch_.size();
  const RobustStats s = robustStats(scratch_);
  baseline_ = s.median;
  noise_ = s.sigma;

  float thr;
  if (p_.mode == Mode::Half && p_.bright > p_.dark) {
    thr = 0.5f * (static_cast<float>(p_.dark) + static_cast<float>(p_.bright));
  } else {
    const float rise = std::max(static_cast<float>(p_.delta), p_.k * noise_);
    thr = static_cast<float>(baseline_) + rise;
  }
  threshold_ = static_cast<uint16_t>(std::min(4095.0f, std::ceil(thr)));

  peak_ = 0;
  candidate_ = false;
  state_ = State::Armed;
}

}  // namespace lat
