#!/usr/bin/env python3
"""Host tool for the ESP32 glass-to-glass latency tester.

  python latency.py ports
  python latency.py send   --port COM5 info
  python latency.py record --port COM5 --n 250 --label "DJI O4 race" --out runs/dji.csv
  python latency.py process runs/dji.raw.npz --profile default --set delta=20
  python latency.py curves runs/dji.raw.npz [--trial 12 | --each]
  python latency.py profile list | show NAME | lock NAME
  python latency.py record --port COM5 --zero --n 50 --label "zero" --out runs/zero.csv
  python latency.py plot runs/dji.csv
  python latency.py compare runs/dji.csv runs/hdzero.csv --out runs/compare.png
  python latency.py trace --port COM5 --out runs/trace_dji.csv
  python latency.py trace --replot runs/trace_dji.csv

Opening the port does not reset the board (DTR and RTS stay low), so the
zero offset and `set` parameters survive between commands.

`record` saves every trial's raw samples (<out>.raw.npz) and computes the results CSV
from them on the PC with a processing profile (host/profiles/), so the same raw data can
be reprocessed later with `process` and other parameters.
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as _dt
import math
import re
import sys
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import profiles
from detector import Params, detect

BAUD = 921600  # firmware 0.2.0 and later
KV_RE = re.compile(r"(\w+)=(\S+)")

# ----------------------------------------------------------------- parsing


def parse_kv(line: str) -> dict[str, str]:
    """key=value pairs from a firmware comment line."""
    return dict(KV_RE.findall(line))


@dataclass
class Trial:
    trial: int
    status: str  # "ok" or "timeout"
    raw_us: int | None = None
    latency_us: int | None = None
    baseline: int | None = None
    peak: int | None = None


def parse_result_line(line: str) -> Trial | None:
    """Parses an `R,...` or `T,...` firmware line; returns None for anything else."""
    parts = line.strip().split(",")
    if parts[0] == "R" and len(parts) == 6:
        _, trial, raw, lat, base, peak = parts
        return Trial(int(trial), "ok", int(raw), int(lat), int(base), int(peak))
    if parts[0] == "T" and len(parts) >= 2:
        return Trial(int(parts[1]), "timeout")
    return None


@dataclass
class Run:
    path: Path
    label: str
    meta: dict[str, str] = field(default_factory=dict)
    trials: list[Trial] = field(default_factory=list)

    @property
    def latencies_ms(self) -> list[float]:
        return [t.latency_us / 1000.0 for t in self.trials if t.status == "ok"]

    @property
    def timeouts(self) -> int:
        return sum(1 for t in self.trials if t.status == "timeout")


CSV_COLUMNS = ["trial", "status", "raw_us", "latency_us", "baseline", "peak"]


def parse_run(path: str | Path) -> Run:
    """Reads a CSV written by `record`."""
    path = Path(path)
    run = Run(path=path, label=path.stem)
    data_lines = []
    with open(path, newline="", encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                body = line[1:].strip()
                if body.startswith("label:"):
                    run.label = body[len("label:"):].strip()
                elif body.startswith("processing "):
                    run.meta.update({"proc_" + k: v for k, v in parse_kv(body).items()})
                elif body.startswith(("run start", "run kind", "run end", "info")):
                    run.meta.update(parse_kv(body))
                elif ":" in body:
                    k, v = body.split(":", 1)
                    run.meta[k.strip()] = v.strip()
            elif line.strip():
                data_lines.append(line)
    for row in csv.DictReader(data_lines):
        def num(key):
            v = row.get(key, "")
            return int(v) if v not in ("", None) else None

        run.trials.append(Trial(int(row["trial"]), row["status"], num("raw_us"), num("latency_us"),
                                num("baseline"), num("peak")))
    return run


# ------------------------------------------------------------------- stats

# Student's t, two-sided 95 % (0.975 quantile), df = 1..30.
_T975 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
         2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
         2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]


def t_crit_95(df: int) -> float:
    """Two-sided 95 % Student's t critical value."""
    if df < 1:
        return float("nan")
    if df <= 30:
        return _T975[df - 1]
    z = 1.959963984540054
    # Cornish-Fisher expansion; error < 1e-4 for df > 30.
    return (z + (z**3 + z) / (4 * df) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * df**3))


def _percentile(sorted_vals: list[float], p: float) -> float:
    """Linear-interpolated percentile (numpy's default method)."""
    if not sorted_vals:
        return float("nan")
    pos = (len(sorted_vals) - 1) * p / 100.0
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def compute_stats(values_ms: list[float]) -> dict[str, float]:
    v = sorted(values_ms)
    n = len(v)
    out = {"n": n}
    if n == 0:
        return out
    mean = sum(v) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0
    ci = t_crit_95(n - 1) * sd / math.sqrt(n) if n > 1 else float("nan")
    out.update(min=v[0], median=_percentile(v, 50), mean=mean, p95=_percentile(v, 95), max=v[-1],
               sd=sd, ci95=ci, ci95_lo=mean - ci, ci95_hi=mean + ci)
    return out


def format_stats(s: dict[str, float]) -> str:
    if s["n"] == 0:
        return "n=0"
    return (f"n={s['n']}  min={s['min']:.2f}  median={s['median']:.2f}  mean={s['mean']:.2f} "
            f"(95% CI {s['ci95_lo']:.2f}-{s['ci95_hi']:.2f})  p95={s['p95']:.2f}  "
            f"max={s['max']:.2f}  sd={s['sd']:.2f}  [ms]")


# ---------------------------------------------------------------- plotting


def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def _bins_1ms(values: list[float]) -> list[float]:
    lo = math.floor(min(values))
    hi = math.ceil(max(values))
    if hi <= lo:
        hi = lo + 1
    return list(range(lo, hi + 2))


def plot_run(run: Run, out: Path) -> Path:
    plt = _plt()
    lat = run.latencies_ms
    s = compute_stats(lat)
    fig, ax = plt.subplots(figsize=(9, 5))
    if lat:
        ax.hist(lat, bins=_bins_1ms(lat), color="#4878a8", edgecolor="white")
        ax.axvline(s["median"], color="#c0392b", lw=1.5, label=f"median {s['median']:.1f} ms")
        ax.axvline(s["min"], color="#27ae60", lw=1.2, ls="--", label=f"min {s['min']:.1f} ms")
        text = (f"n = {s['n']}  (timeouts {run.timeouts})\n"
                f"min     {s['min']:.2f} ms\nmedian  {s['median']:.2f} ms\n"
                f"mean    {s['mean']:.2f} ms\n95% CI  {s['ci95_lo']:.2f}-{s['ci95_hi']:.2f} ms\n"
                f"p95     {s['p95']:.2f} ms\nmax     {s['max']:.2f} ms\nsd      {s['sd']:.2f} ms")
        ax.text(0.98, 0.97, text, transform=ax.transAxes, ha="right", va="top", family="monospace",
                fontsize=9, bbox=dict(boxstyle="round", fc="white", ec="#999999"))
        ax.legend(loc="upper left")
    ax.set_xlabel("glass-to-glass latency (ms), 1 ms bins")
    ax.set_ylabel("trials")
    ax.set_title(run.label)
    fig.tight_layout()
    fig.savefig(out, dpi=120)
    plt.close(fig)
    return out


def plot_compare(runs: list[Run], out: Path) -> Path:
    plt = _plt()
    fig, (ax_h, ax_b) = plt.subplots(2, 1, figsize=(10, 4 + 0.5 * len(runs) + 3),
                                     gridspec_kw={"height_ratios": [3, 1 + 0.3 * len(runs)]})
    all_lat = [x for r in runs for x in r.latencies_ms]
    bins = _bins_1ms(all_lat) if all_lat else 10
    for r in runs:
        if r.latencies_ms:
            ax_h.hist(r.latencies_ms, bins=bins, histtype="step", lw=2,
                      label=f"{r.label} (median {compute_stats(r.latencies_ms)['median']:.1f} ms)")
    ax_h.set_xlabel("glass-to-glass latency (ms), 1 ms bins")
    ax_h.set_ylabel("trials")
    ax_h.legend()
    ax_b.boxplot([r.latencies_ms or [math.nan] for r in runs], orientation="horizontal", whis=(0, 100))
    ax_b.set_yticks(range(1, len(runs) + 1), [r.label for r in runs])
    ax_b.set_xlabel("latency (ms); whiskers = min / max")
    ax_b.set_xlim(ax_h.get_xlim())
    fig.tight_layout()
    fig.savefig(out, dpi=120)
    plt.close(fig)
    return out


def summary_table(runs: list[Run]) -> str:
    head = f"{'label':<28}{'n':>5}{'t/o':>5}{'min':>8}{'median':>8}{'mean':>8}{'ci95':>7}{'p95':>8}{'max':>8}{'sd':>7}"
    rows = [head, "-" * len(head)]
    for r in runs:
        s = compute_stats(r.latencies_ms)
        if s["n"] == 0:
            rows.append(f"{r.label[:27]:<28}{0:>5}{r.timeouts:>5}")
            continue
        rows.append(f"{r.label[:27]:<28}{s['n']:>5}{r.timeouts:>5}{s['min']:>8.2f}{s['median']:>8.2f}"
                    f"{s['mean']:>8.2f}{s['ci95']:>7.2f}{s['p95']:>8.2f}{s['max']:>8.2f}{s['sd']:>7.2f}")
    return "\n".join(rows)


@dataclass
class Trace:
    meta: dict[str, str]
    t_us: list[int]
    adc: list[int]
    detected_us: int | None


def parse_trace_lines(lines: list[str]) -> Trace:
    meta: dict[str, str] = {}
    t, a = [], []
    detected = None
    for line in lines:
        line = line.strip()
        if line.startswith("# trace start"):
            meta.update(parse_kv(line))
        elif line.startswith("# trace end"):
            kv = parse_kv(line)
            meta.update({k: v for k, v in kv.items() if k != "detected_us"})
            d = int(kv.get("detected_us", "-1"))
            detected = d if d >= 0 else None
        elif line.startswith("S,"):
            _, ts, v = line.split(",")
            t.append(int(ts))
            a.append(int(v))
    return Trace(meta, t, a, detected)


def plot_trace(tr: Trace, out: Path, title: str = "trace") -> Path:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot([x / 1000 for x in tr.t_us], tr.adc, lw=0.7, color="#4878a8", label="raw ADC")
    ax.axvline(0, color="#555555", ls="--", label="stimulus on")
    if tr.detected_us is not None:
        ax.axvline(tr.detected_us / 1000, color="#c0392b", label=f"detected {tr.detected_us / 1000:.2f} ms")
    for key, color in (("baseline", "#27ae60"), ("threshold", "#e67e22")):
        if key in tr.meta:
            ax.axhline(int(tr.meta[key]), color=color, lw=1, label=f"{key} {tr.meta[key]}")
    ax.set_xlabel("time from stimulus (ms)")
    ax.set_ylabel("ADC counts (12-bit)")
    ax.set_title(f"{title}  ({tr.meta.get('rate_hz', '?')} Hz, mode={tr.meta.get('mode', '?')}, "
                 f"win_us={tr.meta.get('win_us', '?')})")
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(out, dpi=120)
    plt.close(fig)
    return out


# --------------------------------------------------------------- raw samples

RAW_FORMAT = "latency-raw-1"


class RawBlockError(ValueError):
    pass


@dataclass
class RawTrial:
    trial: int
    arm_us: int        # detector arm time relative to the stimulus (<= 0)
    t_us: np.ndarray   # int64, relative to the stimulus
    adc: np.ndarray    # uint16


def parse_raw_line(line: str) -> RawTrial:
    """Decodes a `W,<trial>,<n>,<t_first_us>,<arm_us>,<base64>,<crc32>` line (see
    firmware/lib/rawblock). Raises RawBlockError if it is damaged."""
    parts = line.strip().split(",")
    if len(parts) != 7 or parts[0] != "W":
        raise RawBlockError(f"malformed raw line ({len(parts)} fields)")
    try:
        trial, n, t_first, arm = (int(x) for x in parts[1:5])
        data = base64.b64decode(parts[5], validate=True)
        crc = int(parts[6], 16)
    except ValueError as e:
        raise RawBlockError(f"malformed raw line: {e}") from None
    if len(data) != 4 * n:
        raise RawBlockError(f"trial {trial}: {len(data)} bytes for {n} samples")
    if zlib.crc32(data) != crc:
        raise RawBlockError(f"trial {trial}: CRC mismatch")
    pairs = np.frombuffer(data, dtype="<u2").reshape(-1, 2)
    t = t_first + np.cumsum(pairs[:, 0].astype(np.int64))  # the first dt is 0
    return RawTrial(trial, arm, t, pairs[:, 1].copy())


@dataclass
class RawRun:
    header: list[str]                  # label, recorded, port, info, set and run lines
    fw_trials: list[Trial]             # the firmware's own live results
    raw: dict[int, RawTrial]
    bad_raw: list[int] = field(default_factory=list)  # trials whose raw block was damaged

    def run_params(self) -> dict[str, str]:
        kv: dict[str, str] = {}
        # The run start line has them all; the earlier ones stand in if it was damaged.
        for start in ("# info params", "# set ", "# run start"):
            for line in self.header:
                if line.startswith(start):
                    kv.update(parse_kv(line))
        return kv


def save_raw(path: Path, rr: RawRun) -> Path:
    trials = sorted(rr.raw)
    starts = np.zeros(len(trials) + 1, dtype=np.int64)
    for i, n in enumerate(trials):
        starts[i + 1] = starts[i] + len(rr.raw[n].t_us)
    fw = rr.fw_trials
    np.savez_compressed(
        path,
        format=np.array(RAW_FORMAT),
        header=np.array(rr.header, dtype=str),
        trial=np.array(trials, dtype=np.int32),
        arm_us=np.array([rr.raw[n].arm_us for n in trials], dtype=np.int32),
        start=starts,
        t_us=np.concatenate([rr.raw[n].t_us for n in trials]) if trials else np.zeros(0, np.int64),
        adc=np.concatenate([rr.raw[n].adc for n in trials]) if trials else np.zeros(0, np.uint16),
        fw_trial=np.array([t.trial for t in fw], dtype=np.int32),
        fw_raw_us=np.array([t.raw_us if t.status == "ok" else -1 for t in fw], dtype=np.int64),
        fw_baseline=np.array([t.baseline if t.status == "ok" else -1 for t in fw], dtype=np.int32),
        fw_peak=np.array([t.peak if t.status == "ok" else -1 for t in fw], dtype=np.int32),
        bad_raw=np.array(rr.bad_raw, dtype=np.int32),
    )
    return path


def load_raw(path: str | Path) -> RawRun:
    with np.load(path, allow_pickle=False) as z:
        if str(z["format"]) != RAW_FORMAT:
            raise ValueError(f"{path}: not a {RAW_FORMAT} file")
        header = [str(x) for x in z["header"]]
        starts = z["start"]
        raw = {}
        for i, n in enumerate(z["trial"]):
            a, b = int(starts[i]), int(starts[i + 1])
            raw[int(n)] = RawTrial(int(n), int(z["arm_us"][i]), z["t_us"][a:b].astype(np.int64), z["adc"][a:b])
        rr = RawRun(header, [], raw, [int(x) for x in z["bad_raw"]])
        offset = int(rr.run_params().get("offset_us", 0))
        for n, r, base, peak in zip(z["fw_trial"], z["fw_raw_us"], z["fw_baseline"], z["fw_peak"]):
            if r < 0:
                rr.fw_trials.append(Trial(int(n), "timeout"))
            else:
                rr.fw_trials.append(Trial(int(n), "ok", int(r), int(r) - offset, int(base), int(peak)))
        return rr


def run_processing_params(rr: RawRun, p: Params) -> Params:
    """Calibration levels are measured on the rig (`cal`), not chosen: a profile that leaves
    dark and bright at 0 takes them from the run's header."""
    if p.dark == 0 and p.bright == 0:
        kv = rr.run_params()
        return p.replace(dark=int(kv.get("dark", 0)), bright=int(kv.get("bright", 0)))
    return p


def process_raw(rr: RawRun, p: Params) -> list[Trial]:
    """Results for every trial the firmware reported, computed from the raw samples."""
    offset = int(rr.run_params().get("offset_us", 0))
    out = []
    for fw in rr.fw_trials:
        rt = rr.raw.get(fw.trial)
        if rt is None:
            out.append(Trial(fw.trial, "no_raw"))
            continue
        d = detect(rt.t_us, rt.adc, p, arm_us=rt.arm_us)
        if d.triggered:
            out.append(Trial(fw.trial, "ok", d.trigger_us, d.trigger_us - offset, d.baseline, d.peak))
        else:
            out.append(Trial(fw.trial, "timeout"))
    return out


def firmware_check(rr: RawRun, p: Params, trials: list[Trial]) -> str:
    """Compares processed results with the firmware's live ones, when the parameters match."""
    fw_p = Params.from_dict(rr.run_params())
    differ = [k for k in Params.names() if getattr(fw_p, k) != getattr(p, k)]
    if differ:
        return f"firmware_match=n/a differs={','.join(differ)}"
    fw = {t.trial: t for t in rr.fw_trials}
    have = [t for t in trials if t.status != "no_raw"]
    same = sum(1 for t in have if (t.status, t.raw_us) == (fw[t.trial].status, fw[t.trial].raw_us))
    return f"firmware_match={same}/{len(have)}"


def comment_line(line: str) -> str:
    """The line as a CSV comment. A status line damaged on the way from the board may not start
    with '#' and may hold any bytes; it is kept, but only as a short readable note."""
    if line.startswith("#") and line.isprintable() and "\ufffd" not in line:
        return line
    return "# damaged line from the board: " + ascii(line[:80])


def write_results(out: Path, head: list[str], trials: list[Trial], tail: list[str]) -> None:
    with open(out, "w", newline="", encoding="utf-8") as f:
        for line in head:
            f.write(comment_line(line) + "\n")
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for t in trials:
            w.writerow([t.trial, t.status, t.raw_us, t.latency_us, t.baseline, t.peak])
        for line in tail:
            f.write(comment_line(line) + "\n")


def processed_csv(rr: RawRun, raw_path: Path, out: Path, prof_name: str, locked: bool, p: Params) -> str:
    """Processes rr with p and writes the results CSV. Returns the firmware check."""
    p = run_processing_params(rr, p)
    trials = process_raw(rr, p)
    check = firmware_check(rr, p, trials)
    head = [l for l in rr.header if not l.startswith(("# run end", "# zero"))]
    head += [f"# processing profile={prof_name} locked={int(locked)} {p.line()}",
             f"# processing raw={raw_path.name} {check} bad_raw={len(rr.bad_raw)}"]
    tail = [l for l in rr.header if l.startswith(("# run end", "# zero"))]
    write_results(out, head, trials, tail)
    return check


# ------------------------------------------------------------------ curves

# Nominal ESP32 curve at 12 dB attenuation: a typical chip, not a calibration of this board.
# The ADC reads 0 for anything below ADC_FLOOR_V.
ADC_FLOOR_V = 0.142
ADC_V_PER_COUNT = 0.0008


def adc_volts(adc) -> np.ndarray:
    return ADC_FLOOR_V + ADC_V_PER_COUNT * np.asarray(adc, dtype=float)


def median_curve(curves: list[RawTrial], step_us: int = 50) -> tuple[np.ndarray, np.ndarray]:
    """Median ADC level at each time, over the span that every curve covers. Trials end at
    different times (detection + post_ms), and past the first end only the slow ones are left,
    which would bend the median."""
    t = np.arange(max(int(c.t_us[0]) for c in curves), min(int(c.t_us[-1]) for c in curves) + 1, step_us)
    return t, np.median([np.interp(t, c.t_us, c.adc) for c in curves], axis=0)


def plot_curves(rr: RawRun, results: list[Trial], out: Path, counts: bool = False,
                y_max: float | None = None) -> Path:
    """Sensor signal against time for the trials in `results`, overlaid."""
    plt = _plt()
    shown = [(rr.raw[r.trial], r) for r in results if r.trial in rr.raw and len(rr.raw[r.trial].t_us)]
    found = [(c, r) for c, r in shown if r.status == "ok"]
    level = np.asarray if counts else adc_volts
    end = max(int(c.t_us[-1]) for c, _ in (found or shown)) / 1000
    peak = max(int(c.adc.max()) for c, _ in shown) if y_max is None else y_max
    top = float(level(max(peak, 50))) * 1.12

    fig, ax = plt.subplots(figsize=(12, 6), dpi=130)
    ax.axvspan(0, end, color="#ffd54a", alpha=0.16, lw=0)
    ax.axvline(0, color="#191919", lw=1.2)
    alpha = 1.0 if len(shown) == 1 else max(0.12, min(0.5, 12 / len(shown)))
    for c, r in shown:
        ax.plot(c.t_us / 1000, level(c.adc), lw=0.9 if len(shown) == 1 else 0.6, alpha=alpha,
                color="#257de0" if r.status == "ok" else "#999999")
    if len(shown) == 1:
        c, r = shown[0]
        title = f"trial {r.trial}"
        if r.status == "ok":
            ax.axvline(r.raw_us / 1000, color="#c0392b", lw=1.2, ls="--",
                       label=f"light detected {r.latency_us / 1000:.2f} ms")
            ax.legend(loc="upper right")
        else:
            title += ", nothing detected"
    else:
        ax.plot([], [], color="#257de0", lw=1, label="one trial")
        if len(found) < len(shown):
            ax.plot([], [], color="#999999", lw=1, label="nothing detected")
        title = f"{len(shown)} trials"
        if found:
            if len(found) > 1:
                t, m = median_curve([c for c, _ in found])
                ax.plot(t / 1000, level(m), color="#191919", lw=2, label="median, while all trials are recording")
            ax.plot([r.raw_us / 1000 for _, r in found], [top * 0.96] * len(found), "|", color="#257de0",
                    ms=11, mew=1.2, label="light detected")
            s = compute_stats([r.latency_us / 1000 for _, r in found])
            title += f", detected at {s['min']:.1f} to {s['max']:.1f} ms, median {s['median']:.1f} ms"
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.11), ncol=4, frameon=False)
    if not counts:
        ax.axhspan(0, ADC_FLOOR_V, color="#999999", alpha=0.18, lw=0)
    ax.set_xlim(-20, end)
    ax.set_ylim(0, top)
    ax.grid(color="#e6e6e6", lw=0.7)
    ax.set_axisbelow(True)
    ax.set_xlabel("time since the LED turned on (ms); yellow = LED on")
    ax.set_ylabel("ADC counts (12-bit)" if counts else "sensor voltage (approx.); gray = too dim to read")
    label = next((l.split(":", 1)[1].strip() for l in rr.header if l.startswith("# label:")), out.stem)
    ax.set_title(f"{label}\n{title}", loc="left", fontsize=11)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return out


# ------------------------------------------------------------------ serial


def list_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports as lp
    return [(p.device, p.description) for p in sorted(lp.comports(), key=lambda p: p.device)]


def require_port(port: str | None) -> str:
    if port:
        return port
    ports = list_ports()
    print("No --port given. Available serial ports:" if ports else "No --port given and no serial ports found.")
    for dev, desc in ports:
        print(f"  {dev:<10} {desc}")
    sys.exit(2)


class Board:
    """Line-based connection to the firmware, opened without resetting the ESP32."""

    def __init__(self, port: str, ser=None):
        if ser is None:
            import serial
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = BAUD
            ser.timeout = 0.2
            ser.dtr = False  # keep the auto-reset circuit idle
            ser.rts = False
            ser.open()
        self.ser = ser
        self._buf = b""

    def close(self):
        self.ser.close()

    def send(self, cmd: str):
        self.ser.write((cmd + "\n").encode())
        self.ser.flush()

    def readline(self, timeout: float) -> str | None:
        end = time.monotonic() + timeout
        while True:
            if b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                return line.decode(errors="replace").rstrip("\r")
            if time.monotonic() > end:
                return None
            self._buf += self.ser.read(self.ser.in_waiting or 1)

    def drain(self, quiet: float = 0.3):
        while self.readline(quiet) is not None:
            pass

    def command(self, cmd: str, until: str | tuple[str, ...], timeout: float = 10.0, echo=None) -> list[str]:
        """Sends cmd and returns lines up to and including the first starting with `until`
        (a prefix or tuple of prefixes). `timeout` is the longest silence allowed between lines."""
        self.send(cmd)
        lines = []
        while True:
            line = self.readline(timeout)
            if line is None:
                raise TimeoutError(f"no '{until}' from the board after '{cmd}' (got {len(lines)} lines)")
            if line.startswith("V,"):
                continue  # leftover stream output
            lines.append(line)
            if echo:
                echo(line)
            if line.startswith(until):
                return lines

    def hello(self) -> list[str]:
        """Stops any stream and returns the `info` lines."""
        self.send("")
        self.send("stream off")
        self.drain()
        return self.command("info", "# info end", timeout=5.0)


def open_board(port: str) -> tuple[Board, list[str]]:
    b = Board(port)
    try:
        info = b.hello()
    except TimeoutError:
        b.close()
        sys.exit(f"No response from {port}. Is the latency firmware flashed and is this the right port?")
    return b, info


# ---------------------------------------------------------------- commands


def cmd_ports(_args):
    ports = list_ports()
    if not ports:
        print("No serial ports found.")
    for dev, desc in ports:
        print(f"{dev:<10} {desc}")


def cmd_send(args):
    board, _ = open_board(require_port(args.port))
    try:
        board.send(" ".join(args.command))
        while (line := board.readline(args.wait)) is not None:
            print(line)
    finally:
        board.close()


def progress(done: int, total: int, elapsed_s: float) -> str:
    """"  50/250   20%   3:20 left", from the pace so far."""
    left = round(elapsed_s / done * (total - done)) if done else 0
    return f"{done:4d}/{total}  {100 * done // total:3d}%  {left // 60:2d}:{left % 60:02d} left"


def lost_trials(trials: list[Trial], run_lines: list[str]) -> list[int]:
    """Trials the firmware counted in `# run end` whose result line never arrived (of
    those requested, if that line itself was lost)."""
    end = next((parse_kv(l) for l in reversed(run_lines) if l.startswith(("# run end", "# host no_run_end"))), {})
    ran = int(end["requested"]) if "requested" in end else int(end.get("ok", 0)) + int(end.get("timeout", 0))
    return sorted(set(range(1, ran + 1)) - {t.trial for t in trials})


def cmd_record(args):
    port = require_port(args.port)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    prof = _load_profile(args.profile)
    board, info = open_board(port)
    header = [f"# label: {args.label}",
              f"# recorded: {_dt.datetime.now().isoformat(timespec='seconds')}",
              f"# port: {port}"]
    header += info
    trials: list[Trial] = []
    run_lines: list[str] = []
    raw: dict[int, RawTrial] = {}
    bad_raw: list[int] = []
    try:
        for kv in args.set or []:
            name, _, value = kv.partition("=")
            lines = board.command(f"set {name} {value}", ("# set ", "# error"), timeout=3.0)
            if lines[-1].startswith("# error"):
                sys.exit(f"set {kv}: {lines[-1]}")
            for line in lines:
                print(line)
            header.extend(lines)

        def on_line(line: str):
            if line.startswith("W,"):
                try:
                    rt = parse_raw_line(line)
                    raw[rt.trial] = rt
                except RawBlockError as e:
                    n = line.split(",")[1] if line.count(",") > 1 else "?"
                    bad_raw.append(int(n) if n.isdigit() else -1)
                    print(f"  raw samples damaged: {e}")
                return
            t = parse_result_line(line)
            if t:
                trials.append(t)
                result = f"{t.latency_us / 1000:7.2f} ms" if t.status == "ok" else "timeout"
                print(f"{progress(t.trial, args.n, time.monotonic() - started)}   {result}", flush=True)
            elif line.startswith("#"):
                run_lines.append(line)
                print(line)
            elif line.strip():
                print(f"  unreadable line from the board: {line[:60]!r}")

        cmd = f"{'zero' if args.zero else 'run'} {args.n}"
        started = time.monotonic()
        try:
            board.command(cmd, "# run end", timeout=10.0, echo=on_line)
        except KeyboardInterrupt:
            print("\nStopping after the current trial...")
            board.send("s")
            while (line := board.readline(5.0)) is not None:
                on_line(line)
                if line.startswith("# run end"):
                    break
        except TimeoutError:
            # The board went quiet without its last line: a lost line must not cost the whole run.
            if not trials:
                raise
            run_lines.append(f"# host no_run_end=1 requested={args.n}")
            print("\nWARNING: the board's last line never arrived. Keeping the trials that did.")
        # zero: the offset line follows the run end
        if args.zero:
            line = board.readline(2.0)
            if line:
                on_line(line)
    finally:
        board.close()

    lost = lost_trials(trials, run_lines)
    if lost:
        run_lines.append(f"# host lost={len(lost)} trials={','.join(map(str, lost))}")
        print(f"\nWARNING: {len(lost)} trial(s) never arrived from the board: {', '.join(map(str, lost))}. "
              f"The results leave them out.")
    if raw or bad_raw:
        rr = RawRun(header + run_lines, trials, raw, bad_raw)
        raw_path = save_raw(out.with_name(out.stem + ".raw.npz"), rr)
        check = processed_csv(rr, raw_path, out, prof.name, prof.locked, prof.params)
        print(f"\nRaw samples: {raw_path} ({len(raw)} trials, {len(bad_raw)} damaged)")
        print(f"Processed with profile {prof.name}: {check}")
    else:
        # Firmware without raw samples (`set raw 0`, or before 0.2.0): its own results.
        head = header + [l for l in run_lines if l.startswith(("# run start", "# run kind"))]
        head.append("# processing none (firmware results; no raw samples)")
        tail = [l for l in run_lines if not l.startswith(("# run start", "# run kind"))]
        write_results(out, head, trials, tail)
    _report(out, args.no_plot)


def _report(out: Path, no_plot: bool):
    run = parse_run(out)
    print(f"Saved {out}")
    print(format_stats(compute_stats(run.latencies_ms)))
    if not no_plot and run.latencies_ms:
        print(f"Plot: {plot_run(run, out.with_suffix('.png'))}")


def _load_profile(name: str) -> profiles.Profile:
    try:
        return profiles.load(name)
    except profiles.ProfileError as e:
        sys.exit(str(e))


def _overrides(p: Params, sets: list[str] | None) -> Params:
    if not sets:
        return p
    changes = {}
    for kv in sets:
        name, eq, value = kv.partition("=")
        if not eq or name not in Params.names():
            sys.exit(f"--set {kv}: expected NAME=VALUE with NAME one of {', '.join(Params.names())}")
        changes[name] = value
    try:
        return p.replace(**changes)
    except ValueError as e:
        sys.exit(f"--set: {e}")


def cmd_process(args):
    prof = _load_profile(args.profile)
    params = _overrides(prof.params, args.set)
    name = prof.name + ("+set" if args.set else "")
    locked = prof.locked and not args.set
    if args.out and len(args.raw) > 1:
        sys.exit("--out works with one raw file only")
    for path in map(Path, args.raw):
        rr = load_raw(path)
        base = path.name[: -len(".raw.npz")] if path.name.endswith(".raw.npz") else path.stem
        out = Path(args.out) if args.out else path.with_name(f"{base}_{name.replace('+', '_')}.csv")
        check = processed_csv(rr, path, out, name, locked, params)
        print(f"{path.name}: profile {name}, {check}")
        _report(out, args.no_plot)


def cmd_profile(args):
    try:
        if args.action == "list":
            for n in profiles.list_names():
                prof = profiles.load(n)
                print(f"{n:<20} {'locked' if prof.locked else 'unlocked':<9} {prof.note}")
        elif args.action == "show":
            prof = profiles.load(args.name)
            print(f"{prof.name} ({'locked' if prof.locked else 'unlocked'}): {prof.note}")
            print(prof.params.line())
        elif args.action == "lock":
            prof = profiles.lock(args.name)
            print(f"Locked {prof.name}: {prof.params.line()}")
    except profiles.ProfileError as e:
        sys.exit(str(e))


def cmd_plot(args):
    for p in args.csv:
        run = parse_run(p)
        out = Path(args.out) if args.out and len(args.csv) == 1 else Path(p).with_suffix(".png")
        print(f"{run.label}: {format_stats(compute_stats(run.latencies_ms))}  timeouts={run.timeouts}")
        if run.latencies_ms:
            print(f"Plot: {plot_run(run, out)}")


def cmd_compare(args):
    runs = [parse_run(p) for p in args.csv]
    print(summary_table(runs))
    print("\nOnly compare runs made on the same rig with the sensor in the same spot.")
    print(f"Plot: {plot_compare(runs, Path(args.out))}")


def cmd_curves(args):
    path = Path(args.raw)
    rr = load_raw(path)
    params = run_processing_params(rr, _overrides(_load_profile(args.profile).params, args.set))
    results = [t for t in process_raw(rr, params) if t.status != "no_raw"]
    if args.trial:
        missing = sorted(set(args.trial) - {t.trial for t in results})
        if missing:
            sys.exit(f"{path.name}: no raw samples for trial {', '.join(map(str, missing))}")
        results = [t for t in results if t.trial in args.trial]
    if not results:
        sys.exit(f"{path.name}: no raw samples to draw")
    base = path.name[: -len(".raw.npz")] if path.name.endswith(".raw.npz") else path.stem
    if args.each:
        folder = Path(args.out) if args.out else path.with_name(f"{base}_curves")
        folder.mkdir(parents=True, exist_ok=True)
        # One vertical scale for all, so the pictures can be compared.
        y_max = max(int(rr.raw[t.trial].adc.max(initial=0)) for t in results)
        for t in results:
            plot_curves(rr, [t], folder / f"trial_{t.trial:04d}.png", args.counts, y_max)
        print(f"Plots: {len(results)} in {folder}")
        return
    suffix = "_curves" + "".join(f"_{n}" for n in sorted(set(args.trial or []))[:5])
    out = Path(args.out) if args.out else path.with_name(f"{base}{suffix}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"Plot: {plot_curves(rr, results, out, args.counts)}")


def cmd_trace(args):
    if args.replot:
        path = Path(args.replot)
        tr = parse_trace_lines(path.read_text(encoding="utf-8").splitlines())
        print(f"Plot: {plot_trace(tr, path.with_suffix('.png'), path.stem)}")
        return
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    board, info = open_board(require_port(args.port))
    try:
        print("Capturing one trial (printing the samples takes a few seconds)...")
        lines = board.command("trace", "# trace end", timeout=10.0)
    finally:
        board.close()
    tr = parse_trace_lines(lines)
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"# recorded: {_dt.datetime.now().isoformat(timespec='seconds')}\n")
        for line in info + lines:
            f.write(line + "\n")
    det = f"{tr.detected_us / 1000:.2f} ms" if tr.detected_us is not None else "none (timeout)"
    print(f"Saved {out}: {len(tr.t_us)} samples, detected {det}, "
          f"baseline {tr.meta.get('baseline')} threshold {tr.meta.get('threshold')} peak {tr.meta.get('peak')}")
    print(f"Plot: {plot_trace(tr, out.with_suffix('.png'), out.stem)}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ports", help="list serial ports").set_defaults(func=cmd_ports)

    p = sub.add_parser("send", help="send one command and print the reply (info, cal, set ..., offset ...)")
    p.add_argument("--port")
    p.add_argument("--wait", type=float, default=2.0, help="stop after this many seconds of silence")
    p.add_argument("command", nargs="+")
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("record", help="run N trials and save a CSV (+ PNG)")
    p.add_argument("--port")
    p.add_argument("--n", type=int, default=250)
    p.add_argument("--label", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--zero", action="store_true", help="zero-reference run: sensor touching the LED; sets the offset")
    p.add_argument("--set", action="append", metavar="PARAM=VALUE", help="firmware `set` before the run (repeatable)")
    p.add_argument("--profile", default="default", help="processing profile for the results (host/profiles/)")
    p.add_argument("--no-plot", action="store_true")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("process", help="compute results from saved raw samples with a processing profile")
    p.add_argument("raw", nargs="+", help="<run>.raw.npz files written by record")
    p.add_argument("--profile", default="default")
    p.add_argument("--set", action="append", metavar="PARAM=VALUE",
                   help="override a profile parameter for this processing (repeatable)")
    p.add_argument("--out", help="results CSV (one raw file only; default <run>_<profile>.csv)")
    p.add_argument("--no-plot", action="store_true")
    p.set_defaults(func=cmd_process)

    p = sub.add_parser("profile", help="list, show or lock processing profiles")
    p.add_argument("action", choices=["list", "show", "lock"])
    p.add_argument("name", nargs="?")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("plot", help="histogram + stats PNG for each CSV")
    p.add_argument("csv", nargs="+")
    p.add_argument("--out", help="PNG path (single CSV only; default: next to the CSV)")
    p.set_defaults(func=cmd_plot)

    p = sub.add_parser("compare", help="overlaid histograms + box plot + summary table")
    p.add_argument("csv", nargs="+")
    p.add_argument("--out", default="compare.png")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("curves", help="plot the recorded signal of every trial, from saved raw samples")
    p.add_argument("raw", help="<run>.raw.npz file written by record")
    p.add_argument("--trial", type=int, action="append", metavar="N", help="only this trial (repeatable)")
    p.add_argument("--each", action="store_true", help="one PNG per trial instead of one overlay")
    p.add_argument("--counts", action="store_true", help="ADC counts instead of approximate volts")
    p.add_argument("--profile", default="default", help="processing profile for the detection marks")
    p.add_argument("--set", action="append", metavar="PARAM=VALUE", help="override a profile parameter (repeatable)")
    p.add_argument("--out", help="PNG path, or the folder with --each (default: next to the raw file)")
    p.set_defaults(func=cmd_curves)

    p = sub.add_parser("trace", help="capture and plot the raw signal of one trial")
    p.add_argument("--port")
    p.add_argument("--out", default="runs/trace.csv")
    p.add_argument("--replot", metavar="CSV", help="re-plot a saved trace instead of capturing")
    p.set_defaults(func=cmd_trace)
    return ap


def main(argv: list[str] | None = None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
