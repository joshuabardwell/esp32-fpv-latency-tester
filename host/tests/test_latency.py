import math
from pathlib import Path

import pytest

import latency

FIX = Path(__file__).parent / "fixtures"


def test_parse_run_fixture():
    run = latency.parse_run(FIX / "sample_run.csv")
    assert run.label == "Synthetic fixture (not a real measurement)"
    assert len(run.trials) == 12
    assert run.timeouts == 2
    assert len(run.latencies_ms) == 10
    assert run.latencies_ms[0] == 30.0
    assert run.meta["mode"] == "rise"
    assert run.meta["win_us"] == "1000"
    assert run.meta["offset_us"] == "150"
    assert run.meta["kind"] == "run"
    assert run.meta["ok"] == "10"
    assert run.meta["port"] == "COM_TEST"


def test_parse_result_lines():
    t = latency.parse_result_line("R,7,30150,30000,310,2480")
    assert (t.trial, t.status, t.raw_us, t.latency_us, t.baseline, t.peak) == (7, "ok", 30150, 30000, 310, 2480)
    t = latency.parse_result_line("T,8,timeout")
    assert (t.trial, t.status, t.latency_us) == (8, "timeout", None)
    assert latency.parse_result_line("# run end ok=1 timeout=0") is None
    assert latency.parse_result_line("V,1234,300,290,320") is None


def test_stats_known_values():
    s = latency.compute_stats([10, 11, 12, 13, 14])
    assert s["n"] == 5
    assert s["min"] == 10 and s["max"] == 14
    assert s["median"] == 12 and s["mean"] == 12
    assert s["sd"] == pytest.approx(math.sqrt(2.5))
    assert s["ci95"] == pytest.approx(2.776 * math.sqrt(2.5) / math.sqrt(5), rel=1e-4)
    assert s["p95"] == pytest.approx(13.8)


def test_stats_fixture():
    s = latency.compute_stats(latency.parse_run(FIX / "sample_run.csv").latencies_ms)
    assert s["n"] == 10
    assert s["min"] == 28.0
    assert s["max"] == 35.0
    assert s["median"] == pytest.approx(31.5)
    assert s["mean"] == pytest.approx(31.45)
    assert s["ci95_lo"] < s["mean"] < s["ci95_hi"]


def test_stats_empty_and_single():
    assert latency.compute_stats([]) == {"n": 0}
    s = latency.compute_stats([5.0])
    assert s["mean"] == 5.0 and s["sd"] == 0.0 and math.isnan(s["ci95"])


@pytest.mark.parametrize("df,expected", [(1, 12.706), (10, 2.228), (30, 2.042), (40, 2.021),
                                         (100, 1.984), (249, 1.9695), (1000, 1.9623)])
def test_t_critical(df, expected):
    assert latency.t_crit_95(df) == pytest.approx(expected, abs=6e-4)


def test_plot_and_compare_write_png(tmp_path):
    run = latency.parse_run(FIX / "sample_run.csv")
    out = latency.plot_run(run, tmp_path / "run.png")
    assert out.stat().st_size > 1000
    out = latency.plot_compare([run, run], tmp_path / "cmp.png")
    assert out.stat().st_size > 1000
    table = latency.summary_table([run])
    assert "31.50" in table and "Synthetic" in table


def test_trace_parse_and_plot(tmp_path):
    lines = (FIX / "sample_trace.csv").read_text().splitlines()
    tr = latency.parse_trace_lines(lines)
    assert len(tr.t_us) == 8
    assert tr.detected_us == 30000
    assert tr.meta["threshold"] == "350"
    assert tr.meta["peak"] == "2460"
    assert latency.plot_trace(tr, tmp_path / "trace.png").stat().st_size > 1000


def test_cli_plot(tmp_path):
    out = tmp_path / "cli.png"
    latency.main(["plot", str(FIX / "sample_run.csv"), "--out", str(out)])
    assert out.exists()


class FakeFirmware:
    """Stands in for the serial port: answers commands the way the firmware does."""

    PARAMS = ("mode=rise win_us={win} delta=40 k=6 hold_us=300 offset_us=0 bridge_us=10000 baseline_ms=50 "
              "dark=0 bright=0 gap_ms=400-900 timeout_ms=300 post_ms=20 stream_ms=20")

    def __init__(self):
        self.out = b"V,1,300,299,301\n"  # leftover stream output, must be ignored
        self.inbuf = b""
        self.win = 1000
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
        params = self.PARAMS.format(win=self.win)
        if cmd == "stream off":
            self._emit("# stream off")
        elif cmd == "info":
            self._emit("# info fw=0.1.0 board=esp32dev", "# info rate_hz=24000 sample_us=41.7",
                       "# info params " + params, "# info end")
        elif cmd.startswith("set win_us "):
            self.win = int(cmd.split()[-1])
            self._emit("# set " + self.PARAMS.format(win=self.win))
        elif cmd == "run 3":
            self._emit(f"# run start n=3 {params}", "# run kind=run fw=0.1.0",
                       "R,1,30150,30150,310,2480", "V,2,300,299,301", "T,2,timeout",
                       "R,3,31150,31150,311,2470", "# run end ok=2 timeout=1")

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


def test_record_against_fake_board(tmp_path, monkeypatch):
    fake = FakeFirmware()
    real_board = latency.Board
    monkeypatch.setattr(latency, "Board", lambda port: real_board(port, ser=fake))
    out = tmp_path / "runs" / "fake.csv"
    latency.main(["record", "--port", "COMX", "--n", "3", "--label", "Fake rig",
                  "--out", str(out), "--set", "win_us=3000"])
    assert fake.received[-1] == "run 3"
    assert "set win_us 3000" in fake.received
    run = latency.parse_run(out)
    assert run.label == "Fake rig"
    assert [t.status for t in run.trials] == ["ok", "timeout", "ok"]
    assert run.latencies_ms == [30.15, 31.15]
    assert run.meta["win_us"] == "3000"
    assert run.meta["timeout"] == "1"
    assert out.with_suffix(".png").exists()


def test_record_requires_port(capsys, monkeypatch):
    monkeypatch.setattr(latency, "list_ports", lambda: [("COM9", "USB serial")])
    with pytest.raises(SystemExit):
        latency.main(["record", "--label", "x", "--out", "x.csv"])
    assert "COM9" in capsys.readouterr().out
