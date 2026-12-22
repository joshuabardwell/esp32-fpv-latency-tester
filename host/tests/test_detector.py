"""Tests for host/detector.py.

The synthetic cases mirror firmware/test/test_detector/test_detector.cpp (same signals,
same expected results), so the Python copy and the firmware are held to one spec. The
fixture cases check it against real HDZero Goggles 2 traces and the firmware's own result.
"""
import math
from pathlib import Path

import numpy as np
import pytest

import latency
import profiles
from detector import Params, _robust, detect, remove_hum

FIX = Path(__file__).parent / "fixtures"

DT = 50            # 20 kHz sampling
T_ARM = 200000     # stimulus at 200 ms (absolute), 0 in detector time
DARK = 300
BRIGHT = 2500
NO_TIMEOUT = dict(timeout_ms=100000)


def clamp(v):
    return 0 if v < 0 else 4095 if v > 4095 else int(round(v))


def run_trial(signal, t_end, p=Params(), t_arm=T_ARM):
    """Samples `signal` (absolute time) from 0 to t_end; returns the Detection with times
    relative to the stimulus at t_arm."""
    t = np.arange(0, t_end, DT)
    v = [clamp(signal(int(x))) for x in t]
    return detect(t - t_arm, v, p.replace(**NO_TIMEOUT))


def next_sample(t):
    return math.ceil(t / DT) * DT


def rel(t_abs):
    return t_abs - T_ARM


def pwm_on(t, period, duty, phase):
    return math.fmod(t + phase, period) < duty * period


# ------------------------------------------------------------------ helpers


def test_robust_stats():
    med, sigma = _robust([100, 102, 98, 101, 99, 100, 4000])
    assert med == 100
    assert sigma == pytest.approx(1.4826, abs=0.01)  # MAD = 1; the outlier is ignored


def test_baseline_uses_only_last_window():
    d = run_trial(lambda t: 3000 if t < 100000 else DARK, T_ARM + 1000)
    assert d.baseline == DARK
    assert d.threshold == DARK + 40
    assert abs(d.baseline_n - 1000) <= 2


def test_params_from_firmware_line():
    kv = latency.parse_kv("mode=rise win_us=5000 delta=30 k=6 hold_us=300 offset_us=21 bridge_us=10000 "
                          "despike=0 baseline_ms=50 dark=0 bright=0 gap_ms=400-900 timeout_ms=300")
    p = Params.from_dict(kv)
    assert (p.win_us, p.delta, p.despike, p.k) == (5000, 30, 0, 6.0)
    with pytest.raises(ValueError):
        Params.from_dict({"mode": "fast"})


# ---------------------------------------------------------- firmware mirror


def test_clean_step_within_one_sample():
    step = T_ARM + 25010.0
    d = run_trial(lambda t: BRIGHT if t >= step else DARK, T_ARM + 300000)
    assert d.triggered
    assert d.trigger_us == rel(next_sample(step))
    assert d.peak == BRIGHT


def test_noisy_step_detected_within_200us():
    rng = np.random.default_rng(1234)
    for trial in range(50):
        step = T_ARM + 20000.0 + trial * 517.0
        noise = rng.normal(0, 10, size=(T_ARM + 300000) // DT + 1)
        d = run_trial(lambda t: (BRIGHT if t >= step else DARK) + noise[t // DT], T_ARM + 300000)
        assert d.triggered
        assert abs(d.trigger_us - rel(step)) <= 200


def test_noise_no_false_trigger_in_10s_dark():
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 10, size=(T_ARM + 10_000_000) // DT + 1)
    d = run_trial(lambda t: DARK + noise[t // DT], T_ARM + 10_000_000)
    assert not d.triggered
    assert d.noise > 0


@pytest.mark.parametrize("freq_hz", [240.0, 1000.0])
def test_pwm_bright_level(freq_hz):
    # Bright level PWM-modulated, dark level black. Expect the first on sample at or after the
    # step that has an on sample after it (despike drops a one-sample on-phase tail).
    duty, period = 0.30, 1e6 / freq_hz
    for i in range(40):
        phase = period * i / 40.0
        step = T_ARM + 30000.0 + 13.0 * i
        sig = lambda t: BRIGHT if (t >= step and pwm_on(t, period, duty, phase)) else DARK  # noqa: E731
        expected = next_sample(step)
        while not (pwm_on(expected, period, duty, phase) and pwm_on(expected + DT, period, duty, phase)):
            expected += DT
        d = run_trial(sig, T_ARM + 300000)
        assert d.trigger_us == rel(expected)
        assert d.trigger_us - rel(step) <= period


def test_pwm_dark_level_with_long_window():
    period = 1e6 / 240.0
    step = T_ARM + 40000.0

    def sig(t):
        if not pwm_on(t, period, 0.3, 0.0):
            return DARK
        return 2500 if t >= step else 450

    expected = next_sample(step)
    while not pwm_on(expected, period, 0.3, 0.0):
        expected += DT
    d = run_trial(sig, T_ARM + 300000, Params(win_us=5000))
    assert d.trigger_us == rel(expected)
    assert d.baseline == 450


def test_single_spike_ignored():
    spike = T_ARM + 10000
    assert not run_trial(lambda t: 3500 if t == spike else DARK, T_ARM + 300000).triggered


def test_spike_then_real_step():
    spike, step = T_ARM + 10000, T_ARM + 45000.0
    d = run_trial(lambda t: 3500 if t == spike else (BRIGHT if t >= step else DARK), T_ARM + 300000)
    assert d.trigger_us == rel(next_sample(step))


def glitch_then_step(glitch, step):
    return lambda t: DARK + 240 if t == glitch else (BRIGHT if t >= step else DARK)


def test_glitch_before_step_ignored():
    step = T_ARM + 6020.0
    for glitch in (T_ARM, T_ARM + DT, T_ARM + 1000, T_ARM + 5900):
        d = run_trial(glitch_then_step(glitch, step), T_ARM + 300000)
        assert d.trigger_us == rel(next_sample(step))


def test_glitch_before_step_without_despike_is_reported():
    glitch = T_ARM + 1000
    d = run_trial(glitch_then_step(glitch, T_ARM + 6020.0), T_ARM + 300000, Params(despike=0))
    assert d.trigger_us == rel(glitch)


def test_dropout_after_step_ignored():
    step = T_ARM + 8010.0
    drop = next_sample(step) + 2 * DT
    d = run_trial(lambda t: DARK if t == drop else (BRIGHT if t >= step else DARK), T_ARM + 300000)
    assert d.trigger_us == rel(next_sample(step))


def test_step_at_arm_reports_zero():
    d = run_trial(lambda t: BRIGHT if t >= T_ARM else DARK, T_ARM + 300000)
    assert d.trigger_us == 0


def ramp(step):
    def f(t):
        if t < step:
            return DARK
        return DARK + min(1.0, (t - step) / 5000.0) * (3000 - DARK)
    return f


def test_slow_ramp_rise_mode_triggers_early():
    step = T_ARM + 30000.0
    d = run_trial(ramp(step), T_ARM + 300000)
    assert d.triggered
    assert 0 <= d.trigger_us - rel(step) <= 300


def test_slow_ramp_half_mode_triggers_at_midpoint():
    step = T_ARM + 30000.0
    d = run_trial(ramp(step), T_ARM + 300000, Params(mode="half", dark=DARK, bright=3000))
    assert d.threshold == 1650
    assert abs(d.trigger_us - rel(step + 2500)) <= 200


def test_half_mode_without_cal_falls_back_to_rise():
    d = run_trial(lambda t: DARK, T_ARM + 1000, Params(mode="half"))
    assert d.threshold == DARK + 40


def test_large_noise_raises_threshold():
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 40, size=(T_ARM + 1000) // DT + 1)
    d = run_trial(lambda t: 1000 + noise[t // DT], T_ARM + 1000)
    assert d.threshold > d.baseline + 40
    assert abs(d.threshold - (d.baseline + math.ceil(6.0 * d.noise))) <= 1


def test_hold_zero_triggers_on_first_sample():
    step = T_ARM + 12345.0
    d = run_trial(lambda t: BRIGHT if t >= step else DARK, T_ARM + 300000, Params(hold_us=0))
    assert d.trigger_us == rel(next_sample(step))


def test_timeout_and_post_window():
    # No rise: gives up at timeout_ms. With a rise: stops post_ms after the trigger, so a
    # brighter level after that does not count towards the peak.
    d = detect(np.arange(-60000, 400000, DT), [DARK] * len(range(-60000, 400000, DT)), Params())
    assert not d.triggered
    t = np.arange(-60000, 100000, DT)
    v = [DARK if x < 10000 else (2000 if x < 40000 else 3000) for x in t]
    d = detect(t, v, Params(post_ms=20))
    assert d.trigger_us == 10000
    assert d.peak == 2000


# ------------------------------------------------------- real HDZero traces


@pytest.mark.parametrize("name", ["hdzero_trace_01", "hdzero_trace_02", "hdzero_trace_30"])
def test_matches_firmware_on_real_trace(name):
    tr = latency.parse_trace_lines((FIX / f"{name}.csv").read_text(encoding="utf-8").splitlines())
    p = Params.from_dict(tr.meta).replace(post_ms=1000)  # a trace samples 100 ms regardless
    d = detect(tr.t_us, tr.adc, p)
    assert d.trigger_us == tr.detected_us
    assert d.threshold == int(tr.meta["threshold"])
    assert d.baseline == int(tr.meta["baseline"])
    assert d.peak == int(tr.meta["peak"])


def test_real_trace_despike_difference():
    # trace_30: without despike, a noisy early crossing of the threshold is confirmed 744 us
    # earlier (found in the 2026-12-21 A/B replay).
    tr = latency.parse_trace_lines((FIX / "hdzero_trace_30.csv").read_text(encoding="utf-8").splitlines())
    p = Params.from_dict(tr.meta)
    assert detect(tr.t_us, tr.adc, p.replace(despike=0)).trigger_us == tr.detected_us - 744


# ------------------------------------------------------------- hum removal


def hum(t, phase, freq=60.0):
    w = 2 * np.pi * freq * 1e-6 * t + phase
    return 45 * np.sin(w) + 12 * np.sin(2 * w + 1) + 8 * np.sin(3 * w)


@pytest.mark.parametrize("phase", [0.0, 1.5, 3.0, 4.5])
def test_hum_removed_from_ramp(phase):
    # A slow 100 counts/ms rise from 5 ms, on a 200-count dark level with 60 Hz hum.
    rng = np.random.default_rng(3)
    t = np.arange(-100000, 60000, DT)
    clean = 200 + np.clip((t - 5000) * 0.1, 0, 1500)
    v = np.rint(clean + hum(t, phase) + rng.normal(0, 4, len(t))).astype(int)
    d = detect(t, v, Params(delta=30, hum_hz=60))
    assert d.triggered and d.threshold <= 245
    assert 5150 <= d.trigger_us <= 5600
    late = detect(t, v, Params(delta=30))
    assert late.threshold > 300  # without it, the hum pushes the threshold up


def test_hum_removal_no_false_trigger_in_dark():
    rng = np.random.default_rng(4)
    t = np.arange(-100000, 310000, DT)
    v = np.rint(200 + hum(t, 0.7, 60.03) + rng.normal(0, 4, len(t))).astype(int)  # mains drifts a little
    assert not detect(t, v, Params(delta=30, hum_hz=60)).triggered


def test_hum_removal_leaves_clean_signal_alone():
    t = np.arange(-100000, 40000, DT)
    v = np.where(t >= 7000, 900, 200)
    assert np.array_equal(remove_hum(t, v, 60), v)


def test_hum_removal_needs_dark_samples():
    t = np.arange(-20000, 40000, DT)
    with pytest.raises(ValueError, match="before the stimulus"):
        remove_hum(t, np.full(len(t), 200), 60)
    with pytest.raises(ValueError, match="hum_hz"):
        Params().replace(hum_hz=55)


def test_blank_ignores_long_switch_on_blip():
    # Visor trial 115, 2026-12-22: the blip outlasted hold_us and was reported as 0.00 ms.
    t = np.arange(-100000, 40000, DT)
    v = np.where((t >= 0) & (t < 400), 245, 200) + np.where(t >= 6000, 300, 0)
    p = Params(delta=30, bridge_us=1000)
    assert detect(t, v, p).trigger_us < 100
    assert detect(t, v, p.replace(blank_us=500)).trigger_us == t[np.searchsorted(t, 6000)]
    assert profiles.load("dehum60").params.blank_us == 500


def test_dehum60_ignores_led_switch_on_blip():
    # Real trace, biased sensor. The LED switching on puts a blip at 79 us just over the
    # 30-count threshold; a 10 ms bridge joins it to the real rise at 4.35 ms.
    tr = latency.parse_trace_lines((FIX / "biased_trace_blip.csv").read_text(encoding="utf-8").splitlines())
    p = profiles.load("dehum60").params
    assert detect(tr.t_us, tr.adc, p).trigger_us == 4353
    assert detect(tr.t_us, tr.adc, p.replace(bridge_us=10000, blank_us=0)).trigger_us == 79
    assert tr.detected_us == 5396  # the firmware, with hum in its threshold
