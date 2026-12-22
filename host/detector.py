"""Python copy of the firmware detector (firmware/lib/detector), for processing raw samples.

It follows detector.cpp step by step, including its float32 arithmetic, so that the same
samples and parameters give the same trigger time, baseline, threshold and peak as the
firmware. `hum_hz` (subtract mains hum first) and `blank_us` (ignore the LED's switch-on blip)
are additions the firmware doesn't have; both are off by default. test_detector.py checks this against synthetic signals (mirroring the native
tests) and against real traces with the firmware's own results.

Times are in microseconds relative to the stimulus (LED on = 0).
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, fields

import numpy as np

F32 = np.float32


@dataclass(frozen=True)
class Params:
    """Processing parameters. Names and defaults match the firmware's `set` parameters,
    except hum_hz and blank_us, which exist only here."""

    mode: str = "rise"       # rise | half
    win_us: int = 1000       # max-filter window
    delta: int = 40          # minimum rise above baseline, ADC counts
    k: float = 6.0           # noise multiplier for the rise threshold
    hold_us: int = 300       # crossing must be confirmed this long after it starts
    bridge_us: int = 10000   # longest gap between above-threshold samples within a candidate
    despike: int = 1         # 1: median of 3 raw samples first
    baseline_ms: int = 50    # baseline window before the stimulus
    dark: int = 0            # half mode levels, from `cal`
    bright: int = 0
    post_ms: int = 20        # keep sampling this long after the trigger (bounds the peak)
    timeout_ms: int = 300    # give up this long after the stimulus
    hum_hz: int = 0          # subtract mains hum at this frequency (50 or 60); 0 = off
    blank_us: int = 0        # ignore this long after the LED turns on (its switch-on blip)

    @classmethod
    def names(cls) -> list[str]:
        return [f.name for f in fields(cls)]

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        """From a profile or a firmware params line (string values allowed; unknown keys ignored)."""
        kw = {}
        for f in fields(cls):
            if f.name in d:
                v = d[f.name]
                if f.name == "mode":
                    kw[f.name] = str(v)
                elif f.name == "k":
                    kw[f.name] = float(v)
                else:
                    kw[f.name] = int(v)
        p = cls(**kw)
        if p.mode not in ("rise", "half"):
            raise ValueError(f"mode must be rise or half, not {p.mode!r}")
        if p.hum_hz not in (0, 50, 60):
            raise ValueError(f"hum_hz must be 0, 50 or 60, not {p.hum_hz}")
        return p

    def replace(self, **changes) -> "Params":
        d = asdict(self)
        d.update(changes)
        return Params.from_dict(d)

    def line(self) -> str:
        return " ".join(f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}" for k, v in asdict(self).items())


@dataclass
class Detection:
    triggered: bool
    trigger_us: int | None   # trigger time relative to the stimulus
    baseline: int
    threshold: int
    noise: float
    peak: int
    baseline_n: int


HUM_HARMONICS = 4


def remove_hum(t_us, adc, hum_hz: int, arm_us: int = 0) -> np.ndarray:
    """Samples with mains hum subtracted.

    Fits hum_hz and its harmonics to the dark samples before arm_us, then subtracts that wave
    from the whole trial. Nothing after the LED turns on is used for the fit, so the screen's
    own signal can't leak into it, and the dark level itself is kept.
    """
    t = np.asarray(t_us, dtype=float)
    v = np.asarray(adc, dtype=float)
    dark = t < arm_us
    cycle = 1e6 / hum_hz
    if dark.sum() < 100 or t[dark][-1] - t[dark][0] < 2 * cycle:
        raise ValueError(f"hum removal needs at least {2 * cycle / 1000:.0f} ms of samples before the stimulus")
    w = 2 * np.pi * hum_hz * 1e-6 * t
    waves = np.column_stack([f(h * w) for h in range(1, HUM_HARMONICS + 1) for f in (np.sin, np.cos)])
    d = v[dark]
    d[1:-1] = np.median(np.column_stack([d[:-2], d[1:-1], d[2:]]), axis=1)  # ADC glitches would skew the fit
    coef = np.linalg.lstsq(np.column_stack([np.ones(len(d)), waves[dark]]), d, rcond=None)[0]
    return np.clip(np.rint(v - waves @ coef[1:]), 0, 4095).astype(np.int64)


def _median3(a: int, b: int, c: int) -> int:
    return max(min(a, b), min(max(a, b), c))


def _robust(values: list[int]) -> tuple[int, float]:
    """Median and 1.4826 x MAD, as robustStats() (upper median via nth_element at n/2)."""
    if not values:
        return 0, 0.0
    v = sorted(values)
    mid = len(v) // 2
    med = v[mid]
    dev = sorted(abs(x - med) for x in v)
    return med, float(F32(1.4826) * F32(dev[mid]))


def _threshold(p: Params, baseline: int, noise: float) -> int:
    if p.mode == "half" and p.bright > p.dark:
        thr = F32(0.5) * (F32(p.dark) + F32(p.bright))
    else:
        rise = max(F32(p.delta), F32(p.k) * F32(noise))
        thr = F32(baseline) + rise
    return int(min(F32(4095.0), np.ceil(thr)))


def detect(t_us, adc, p: Params = Params(), arm_us: int = 0) -> Detection:
    """Runs one trial's raw samples through the detector.

    t_us, adc: the trial's samples in time order, t relative to the stimulus.
    arm_us: when the firmware armed the detector, relative to the stimulus (<= 0). Samples
    before it build the baseline; samples from it on are tested.
    """
    if p.hum_hz:
        adc = remove_hum(t_us, adc, p.hum_hz, arm_us)
    win, hold, bridge = p.win_us, p.hold_us, p.bridge_us
    post_us, timeout_us = p.post_ms * 1000, p.timeout_ms * 1000
    maxq: deque[tuple[int, int]] = deque()  # (t, v), values decreasing
    hist: list[tuple[int, int]] = []
    armed = False
    thr = baseline = 0
    noise = 0.0
    baseline_n = 0
    peak = 0
    cand = False
    cand_t = last_above = 0
    trigger = None
    med_t: list[int] = []
    med_v: list[int] = []

    def process(t: int, v: int):
        nonlocal peak, cand, cand_t, last_above, trigger
        while maxq and maxq[0][0] <= t - win:
            maxq.popleft()
        while maxq and maxq[-1][1] <= v:
            maxq.pop()
        maxq.append((t, v))
        f = maxq[0][1]
        if not armed:
            hist.append((t, f))
            return
        if t < arm_us or t < p.blank_us:
            return
        if f > peak:
            peak = f
        if trigger is not None:
            return
        if v > thr:
            if not cand:
                cand, cand_t = True, t
            last_above = t
            if t - cand_t >= hold:
                trigger = cand_t
        elif cand and t - last_above > bridge:
            cand = False

    for t, v in zip(t_us, adc):
        t, v = int(t), int(v)
        if not armed and t >= arm_us:
            lo = arm_us - p.baseline_ms * 1000
            window = [f for (ht, f) in hist if lo <= ht <= arm_us]
            baseline_n = len(window)
            baseline, noise = _robust(window)
            thr = _threshold(p, baseline, noise)
            armed = True
        if p.despike:
            med_t.append(t)
            med_v.append(v)
            if len(med_t) > 3:
                del med_t[0], med_v[0]
            if len(med_t) == 3:
                process(med_t[1], _median3(*med_v))
        else:
            process(t, v)
        if armed:
            if trigger is not None:
                if t - trigger >= post_us:
                    break
            elif t >= timeout_us:
                break
    return Detection(trigger is not None, trigger, baseline, thr, noise, peak, baseline_n)

