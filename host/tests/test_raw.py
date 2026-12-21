"""Raw samples: W-line decoding, record -> .raw.npz -> processed CSV, `process`, profiles."""
import base64
import json
import zlib

import numpy as np
import pytest

import latency
import profiles
from detector import Params

DT = 43
DARK, BRIGHT = 0, 1800


def w_line(trial, t, adc, arm_us=-4):
    t = np.asarray(t, dtype=np.int64)
    dt = np.diff(t, prepend=t[0])
    data = np.column_stack([dt, adc]).astype("<u2").tobytes()
    return f"W,{trial},{len(t)},{t[0]},{arm_us},{base64.b64encode(data).decode()},{zlib.crc32(data):08x}"


def trial_samples(step_us, end_us):
    """Samples from 100 ms before the stimulus; dark, then bright from step_us (None = never)."""
    t = np.arange(-100000 + 21, end_us, DT)
    adc = np.where((t >= step_us) if step_us is not None else np.zeros_like(t, bool), BRIGHT, DARK)
    return t, adc


def first_at_or_after(t, x):
    return int(t[np.searchsorted(t, x)])


# ------------------------------------------------------------------ decoding


def test_raw_line_round_trip():
    t, adc = trial_samples(5000, 30000)
    rt = latency.parse_raw_line(w_line(7, t, adc, arm_us=-3))
    assert rt.trial == 7 and rt.arm_us == -3
    assert np.array_equal(rt.t_us, t)
    assert np.array_equal(rt.adc, adc)


def test_raw_line_damage_detected():
    t, adc = trial_samples(5000, 30000)
    line = w_line(1, t, adc)
    parts = line.split(",")
    bad_crc = ",".join(parts[:6] + [f"{(int(parts[6], 16) ^ 1):08x}"])
    with pytest.raises(latency.RawBlockError, match="CRC"):
        latency.parse_raw_line(bad_crc)
    short = ",".join(parts[:2] + [str(int(parts[2]) + 1)] + parts[3:])
    with pytest.raises(latency.RawBlockError, match="bytes"):
        latency.parse_raw_line(short)
    with pytest.raises(latency.RawBlockError):
        latency.parse_raw_line(line[:-12])  # truncated mid-transfer


# ------------------------------------------------- record against a fake board


class FakeRawFirmware:
    """Answers like firmware 0.2.0: each result line is followed by its raw samples."""

    PARAMS = ("mode=rise win_us=1000 delta=40 k=6 hold_us=300 offset_us={off} bridge_us=10000 despike=1 "
              "baseline_ms=50 dark=0 bright=0 gap_ms=400-900 timeout_ms=300 post_ms=20 stream_ms=20 "
              "led_duty=255 raw=1")

    def __init__(self, offset=21, damage_trial=None):
        self.out = b""
        self.inbuf = b""
        self.offset = offset
        self.damage_trial = damage_trial
        self.received = []

    @property
    def in_waiting(self):
        return len(self.out)

    def _emit(self, *lines):
        self.out += "".join(l + "\n" for l in lines).encode()

    def write(self, data):
        self.inbuf += data
        while b"\n" in self.inbuf:
            line, self.inbuf = self.inbuf.split(b"\n", 1)
            self._handle(line.decode().strip())

    def _handle(self, cmd):
        self.received.append(cmd)
        params = self.PARAMS.format(off=self.offset)
        if cmd == "stream off":
            self._emit("# stream off")
        elif cmd == "info":
            self._emit("# info fw=0.2.0 board=esp32dev", "# info rate_hz=23250 sample_us=43.0",
                       "# info params " + params, "# info end")
        elif cmd == "run 3":
            self._emit(f"# run start n=3 {params}", "# run kind=run fw=0.2.0")
            for trial, step in ((1, 12000), (2, None), (3, 7400)):
                if step is None:
                    t, adc = trial_samples(None, 300000)
                    self._emit(f"T,{trial},timeout")
                else:
                    trig = None
                    t, adc = trial_samples(step, step + 30000)
                    trig = first_at_or_after(t, step)
                    t, adc = t[t < trig + 20000 + DT], adc[t < trig + 20000 + DT]
                    self._emit(f"R,{trial},{trig},{trig - self.offset},0,{BRIGHT}")
                line = w_line(trial, t, adc)
                if trial == self.damage_trial:
                    line = line[:40] + ("A" if line[40] != "A" else "B") + line[41:]
                self._emit(line)
            self._emit("# run end ok=2 timeout=1")

    def flush(self):
        pass

    def read(self, n):
        if not self.out:
            import time
            time.sleep(0.01)
        chunk, self.out = self.out[:n], self.out[n:]
        return chunk

    def close(self):
        pass


def record(tmp_path, monkeypatch, fake, *extra):
    real_board = latency.Board
    monkeypatch.setattr(latency, "Board", lambda port: real_board(port, ser=fake))
    out = tmp_path / "runs" / "fake.csv"
    latency.main(["record", "--port", "COMX", "--n", "3", "--label", "Fake raw rig", "--out", str(out),
                  "--no-plot", *extra])
    return out


def test_record_saves_raw_and_processes(tmp_path, monkeypatch):
    out = record(tmp_path, monkeypatch, FakeRawFirmware(offset=21))
    raw_path = out.with_name("fake.raw.npz")
    assert raw_path.exists()
    run = latency.parse_run(out)
    assert run.label == "Fake raw rig"
    assert [t.status for t in run.trials] == ["ok", "timeout", "ok"]
    t1, _ = trial_samples(12000, 42000)
    t3, _ = trial_samples(7400, 37400)
    assert [t.raw_us for t in run.trials if t.status == "ok"] == [first_at_or_after(t1, 12000),
                                                                  first_at_or_after(t3, 7400)]
    assert run.trials[0].latency_us == run.trials[0].raw_us - 21
    assert run.meta["proc_profile"] == "default"
    assert run.meta["proc_firmware_match"] == "3/3"
    assert run.meta["proc_delta"] == "40"
    assert run.meta["timeout"] == "1"  # run end line kept

    rr = latency.load_raw(raw_path)
    assert sorted(rr.raw) == [1, 2, 3]
    assert [t.status for t in rr.fw_trials] == ["ok", "timeout", "ok"]
    assert rr.raw[1].arm_us == -4


def test_record_damaged_raw_block(tmp_path, monkeypatch):
    out = record(tmp_path, monkeypatch, FakeRawFirmware(damage_trial=3))
    run = latency.parse_run(out)
    assert [t.status for t in run.trials] == ["ok", "timeout", "no_raw"]
    assert run.meta["proc_bad_raw"] == "1"
    assert run.meta["proc_firmware_match"] == "2/2"
    assert len(run.latencies_ms) == 1


def test_process_with_override(tmp_path, monkeypatch, capsys):
    out = record(tmp_path, monkeypatch, FakeRawFirmware())
    raw_path = out.with_name("fake.raw.npz")
    latency.main(["process", str(raw_path), "--set", "delta=1000", "--set", "despike=0", "--no-plot"])
    res = out.with_name("fake_default_set.csv")
    run = latency.parse_run(res)
    assert run.meta["proc_profile"] == "default+set"
    assert run.meta["proc_locked"] == "0"
    assert run.meta["proc_delta"] == "1000"
    assert run.meta["proc_firmware_match"] == "n/a"
    assert run.meta["proc_differs"] == "delta,despike"
    assert [t.status for t in run.trials] == ["ok", "timeout", "ok"]
    with pytest.raises(SystemExit):
        latency.main(["process", str(raw_path), "--set", "nonsense=1"])


def test_processing_takes_cal_levels_from_run():
    rr = latency.RawRun(["# run start n=1 mode=half dark=120 bright=900 offset_us=0"], [], {})
    p = latency.run_processing_params(rr, Params(mode="half"))
    assert (p.dark, p.bright) == (120, 900)
    p = latency.run_processing_params(rr, Params(mode="half", dark=50, bright=60))
    assert (p.dark, p.bright) == (50, 60)


# ------------------------------------------------------------------ profiles


def test_default_profile_is_firmware_defaults():
    prof = profiles.load("default")
    assert prof.params == Params()
    assert not prof.locked


def test_lock_and_tamper(tmp_path):
    profiles.save(profiles.Profile("trial", Params(delta=25), False, "tuning"), tmp_path)
    prof = profiles.lock("trial", tmp_path)
    assert prof.locked
    assert profiles.load("trial", tmp_path).params.delta == 25
    with pytest.raises(profiles.ProfileError, match="already locked"):
        profiles.lock("trial", tmp_path)
    path = tmp_path / "trial.json"
    data = json.loads(path.read_text())
    data["params"]["delta"] = 26
    path.write_text(json.dumps(data))
    with pytest.raises(profiles.ProfileError, match="edited"):
        profiles.load("trial", tmp_path)


def test_profile_validation(tmp_path):
    (tmp_path / "partial.json").write_text(json.dumps({"locked": True, "params": {"delta": 20}}))
    with pytest.raises(profiles.ProfileError, match="every parameter"):
        profiles.load("partial", tmp_path)
    (tmp_path / "typo.json").write_text(json.dumps({"params": {"detla": 20}}))
    with pytest.raises(profiles.ProfileError, match="unknown"):
        profiles.load("typo", tmp_path)
    (tmp_path / "loose.json").write_text(json.dumps({"params": {"delta": 20}}))
    assert profiles.load("loose", tmp_path).params == Params(delta=20)
    with pytest.raises(profiles.ProfileError):
        profiles.load("../default", tmp_path)
