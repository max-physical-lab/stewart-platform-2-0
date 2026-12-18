"""host/tapes/tapestat.py is the one home of a run's statistics and command identity. On a leg-bench run
(tests/fixtures/legs_realrun.jsonl.gz) it gives, bit for bit, what host/tapes/tapestat.py gave before the move (3cb331ce), and the gap
table of it is unchanged. (The file's own stat line is the engine's, computed on its in-memory ticks before they were rounded into the
file: it differs in the 6th digit and is not the reference.)"""

from pathlib import Path

import numpy as np
import pytest

from host.tapes import tape, tapestat
from host.tapes import tapestat as runstat
from host.analysis import gap
from host.analysis.replay import request
from host.tapes.tape import TapeFile

RUN = Path(__file__).resolve().parent / "fixtures/legs_realrun.jsonl.gz"
GOLDEN = {
    "slow": False,
    "n": 2031,
    "peak": 96.37609372268753,
    "delay_ms": 12.599999999999994,
    "delay_leg_ms": [
        12.299999999999992,
        12.499999999999996,
        12.899999999999995,
        12.399999999999991,
        12.399999999999991,
        13.099999999999994,
    ],
    "delay_legs": [0, 1, 2, 3, 4, 5],
    "rms": 0.12881291452451724,
    "rms_leg": [
        0.11316024845347297,
        0.1436213450678144,
        0.12039386486496223,
        0.14274583854746434,
        0.11727026806633173,
        0.13229095285987186,
    ],
    "max": 0.7497713709678422,
    "bias": 0.048290843148161545,
    "unread_leg": [0, 0, 0, 0, 0, 0],
}
GAP_GOLDEN = [
    "run                                    machine  peak  delay ms  spread  rms deg  max deg    bias",
    "a                                         real    96     12.60    0.80    0.129    0.750   0.048",
    "b                                          emu    96     12.60    0.80    0.129    0.750   0.048",
    "  vs a                                            +0     +0.00   +0.00   +0.000   +0.000  +0.000",
]


def _rec(ticks, header=None, end=None, path="x.jsonl") -> TapeFile:
    return TapeFile(path, header=header or {}, ticks=ticks, end=end)


def _run_ticks(n: int, dt: float = tape.REPLAY_DT, traj=None) -> list[dict]:
    """A running ramp of n ticks: prog k*dt, command the trajectory (default: a 10 deg/s ramp on every leg)."""
    th = np.array([[16 + 10 * k * dt] * 6 for k in range(n)]) if traj is None else traj
    return [
        {
            "kind": "tick",
            "t": 1.0 + k * dt,
            "phase": "running",
            "prog": k * dt,
            "theta_cmd": th[k].tolist(),
            "theta_read": th[k].tolist(),
        }
        for k in range(n)
    ]


def test_runstat_is_tapestat():
    assert runstat.stat is tapestat.stat and runstat.MIN_PEAK == tapestat.MIN_PEAK
    assert tapestat.MIN_PEAK == pytest.approx(
        360.0 / 2**18 / 1e-4
    )  # one encoder count per fine step: 13.7 deg/s, derived
    assert runstat.MAX_DELAY == tapestat.MAX_DELAY == 0.060


def test_the_runs_stat_is_the_pre_move_algorithms_bit_for_bit():
    assert tapestat.stat_of(tape.read(str(RUN))) == GOLDEN


def test_min_peak_is_a_parameter_with_the_old_default():
    t = [k * 1e-3 for k in range(100)]
    cmd = [[0.001 * k] * 6 for k in range(100)]  # 1 deg/s
    assert tapestat.stat(t, cmd, cmd)["slow"] is True
    assert (
        tapestat.stat(t, cmd, cmd, min_peak=0.5, min_leg=0.0)["slow"] is False
    )  # the run gate; the per-leg gate is its own test


def test_gap_table_is_unchanged():
    s = tapestat.stat_of(tape.read(str(RUN)))
    assert tapestat.table([("a", "real", s), ("b", "emu", s)]) == GAP_GOLDEN


def test_command_keeps_final_sample():
    n = 37
    traj = np.stack([16 + np.sin(np.arange(n) * 0.3) * (k + 1) for k in range(6)], 1)
    c = tapestat.command(_rec(_run_ticks(n, traj=traj)))
    assert len(c) == n and np.allclose(c[-1], traj[-1], atol=1e-12) and np.allclose(c[0], traj[0], atol=1e-12)


def test_stat_tick_set_is_named():
    rec = tape.read(str(RUN))
    paused = [dict(x, phase="paused") if k % 7 == 0 else x for k, x in enumerate(rec.ticks)]
    r = _rec(paused)
    assert len(tapestat.ticks(r, "running")) < len(tapestat.ticks(r, "commanded")) == len(rec.ticks)
    assert tapestat.stat_of(r, "running") != tapestat.stat_of(r)  # the two sets are two statistics: each is named
    try:
        tapestat.ticks(r, "nope")
    except ValueError as e:
        assert "one of" in str(e)
    else:
        raise AssertionError("an unknown selector must be refused")


def test_replay_label_is_hash_of_sent_bytes_with_root():
    original = _rec(_run_ticks(40), header={"cmd_sha1": "b" * 40})
    assert tapestat.identity(original) == {"cmd_sha1": "b" * 40, "cmd_root": "b" * 40}  # no replay_of: its own root
    replay_of_it = _rec(_run_ticks(40), header={"replay_of": "b" * 40})
    body = request(replay_of_it, 600.0)
    assert (
        body["cmd_sha1"] == tape.command_hash(body["traj"]) and body["dt"] == tape.REPLAY_DT
    )  # the label: the bytes sent
    assert body["replay_of"] == "b" * 40  # the lineage: the original's root, through the replay
    twice = _rec(_run_ticks(40), header={"replay_of": "b" * 40, "cmd_sha1": "c" * 40})
    assert tapestat.identity(twice)["cmd_root"] == "b" * 40  # a replay keeps the root it came from


def test_gap_same_root_no_warning_different_root_warns():
    a = _rec(_run_ticks(40), header={"cmd_sha1": "a" * 40}, path="a.jsonl")
    same = _rec(_run_ticks(40), header={"replay_of": "a" * 40}, path="b.jsonl")
    other = _rec(_run_ticks(40), header={"cmd_sha1": "d" * 40}, path="c.jsonl")
    assert gap.root_warning([a, same]) is None
    warn = gap.root_warning([a, other])
    assert warn is not None and "c" in warn and "cmd_root differs" in warn


def test_lossy_none_for_tape0_true_for_dropped():
    assert tapestat.lossy(_rec([], end={})) is None  # tape/0: its drops are not said
    assert tapestat.lossy(_rec([], end={"dropped": 0})) is False
    assert tapestat.lossy(_rec([], end={"dropped": 2})) is True
    assert tapestat.lossy(_rec([], end={"dropped": 0, "write_error": "OSError()"})) is True
    assert gap.drop_notes([_rec([], end={"dropped": 2}, path="x.jsonl")]) == [
        "NOTE: x: lossy (lines dropped or a write failed: its stat may be off)"
    ]


def test_ledger_appends_each_run_once(tmp_path):
    rec = _rec(
        _run_ticks(40),
        header={"cmd_sha1": "e" * 40, "wall": 1.0, "machine": "emu"},
        end={"dropped": 0},
        path="r1.jsonl",
    )
    row = tapestat.ledger_row(rec, {"slow": True, "n": 40})
    assert row["run"] == "r1" and row["cmd_root"] == "e" * 40 and row["lossy"] is False and row["machine"] == "emu"
    led = str(tmp_path / "led.jsonl")
    assert len(tapestat.append_ledger(led, [row])) == 1 and tapestat.append_ledger(led, [row]) == []


def test_a_tick_time_that_is_not_finite_raises_and_is_not_called_slow():
    """#1382: a time that is not finite (a clock fault: null in the file, NaN once read) was taken as the abscissa, so a fast run came out
    as {"slow": True} with the reason "no leg moves": a false verdict with no error. It raises now, naming the count and the first tick."""
    n = 40
    t = np.arange(n) * tape.REPLAY_DT
    # about 150 deg/s on every leg: a measurable run
    cmd = np.stack([np.linspace(0.0, 30.0, n) + i for i in range(6)], 1)
    assert tapestat.stat(t, cmd, cmd)["slow"] is False
    for k in (20, n - 1):  # a bad time in the middle, and on the last row
        bad = t.copy()
        bad[k] = np.nan
        with pytest.raises(ValueError, match=rf"1 of {n} tick times are not finite \(first at tick {k}\)"):
            tapestat.stat(bad, cmd, cmd)
    inf = t.copy()
    inf[3] = np.inf
    with pytest.raises(ValueError, match=r"1 of 40 tick times are not finite \(first at tick 3\)"):
        tapestat.stat(inf, cmd, cmd)


def _lagged(n: int = 200, lag: float = 0.010) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A 2 Hz sine of 20 deg on every leg (a phase each), read `lag` s behind its command: (t, cmd, read)."""
    t = np.arange(n) * 1e-3
    cmd = np.stack([20.0 * np.sin(2 * np.pi * 2.0 * t + i) for i in range(6)], 1)
    read = np.stack([20.0 * np.sin(2 * np.pi * 2.0 * (t - lag) + i) for i in range(6)], 1)
    return t, cmd, read


def test_a_leg_with_unread_samples_keeps_the_other_legs_and_is_fitted_on_its_reads():
    """#1386: one NaN read made every candidate delay's error NaN, so argmin chose 0 ms for that leg with no error (delay_leg_ms
    [10, 10, 10, 0.0, 10, 10]). A drive that gives no read is NaN by design (host/rtclient/machine.py to_status): its leg is fitted on the
    reads it has, the others are untouched, and the unread samples are counted, never read as 0."""
    t, cmd, read = _lagged()
    clean = tapestat.stat(t, cmd, read)
    assert clean["slow"] is False and clean["delay_leg_ms"] == pytest.approx([10.0] * 6, abs=0.2)
    assert clean["unread_leg"] == [0] * 6
    for bad in (np.nan, np.inf):
        rd = read.copy()
        rd[100:140, 3] = bad  # leg 3 silent for 40 ticks
        got = tapestat.stat(t, cmd, rd)
        assert got["slow"] is False and got["unread_leg"] == [0, 0, 0, 40, 0, 0]
        assert got["delay_leg_ms"] == pytest.approx([10.0] * 6, abs=0.2) and got["delay_ms"] == pytest.approx(
            10.0, abs=0.2
        )
        assert all(np.isfinite(x) for x in (got["rms"], got["max"], got["bias"], *got["rms_leg"]))


def test_a_leg_with_too_few_reads_has_no_delay_and_never_zero():
    """#1386: a leg with fewer than MIN_READS reads gets no delay (None, as a slow leg); its rms is over the reads it has, and None only with
    none. The run's delay is the other legs'. With every leg unread there is no delay at all, and the reason says so."""
    t, cmd, read = _lagged()
    rd = read.copy()
    rd[:, 2] = np.nan
    rd[: len(t) - tapestat.MIN_READS + 1, 5] = np.nan  # one read short of the floor
    got = tapestat.stat(t, cmd, rd)
    assert got["delay_leg_ms"][2] is None and got["delay_leg_ms"][5] is None and got["delay_legs"] == [0, 1, 3, 4]
    assert got["rms_leg"][2] is None and got["unread_leg"][2] == len(t)
    assert got["rms_leg"][5] is not None and np.isfinite(got["rms_leg"][5])  # (19 reads: an rms over them, no delay)
    assert got["delay_ms"] == pytest.approx(10.0, abs=0.2)
    none = tapestat.stat(t, cmd, np.full_like(read, np.nan))
    assert (
        none["delay_ms"] is None
        and none["delay_legs"] == []
        and none["delay_reason"].startswith(f"no leg that moves has {tapestat.MIN_READS} reads")
    )
    assert none["unread_leg"] == [len(t)] * 6


def test_a_command_sample_that_is_not_finite_raises():
    """#1386: the command is the host's own number; a NaN there made the peak NaN and the run "slow". It raises, naming the count, the first
    tick and its leg, as a non-finite tick time does (#1382)."""
    t, cmd, read = _lagged()
    c = cmd.copy()
    c[50, :] = np.nan
    with pytest.raises(ValueError, match=r"6 command sample\(s\) are not finite \(first at tick 50, leg 0\)"):
        tapestat.stat(t, c, read)


def test_a_run_with_a_silent_drive_keeps_its_stat():
    """#1386: a drive that stops answering during a run is `on` with a NaN read until the G474 latches it (rigengine records the tick), so
    the run's buffer holds NaN reads on that leg; the run's stat keeps the other legs' delay and says how many reads that leg lacks."""
    from host.cranklevel import stopstate

    class Eng:
        def log(self, *args: object) -> None:
            pass

    t, cmd, read = _lagged()
    read[150:, 4] = np.nan

    class Run:
        buf = [(float(t[k]), cmd[k].tolist(), read[k].tolist()) for k in range(len(t))]
        stat: dict[str, object] | None = None

        def settle(self, stat: dict[str, object] | None = None) -> None:
            pass

    run = Run()
    stopstate.run_stat(Eng(), run)
    got = run.stat
    assert got is not None and "error" not in got, got
    assert got["unread_leg"] == [0, 0, 0, 0, 50, 0] and got["delay_ms"] == pytest.approx(10.0, abs=0.2)


def test_a_run_whose_stat_fails_is_an_error_on_the_run_not_a_slow_verdict():
    """#1382: a stat that raises (a non-finite tick time) is recorded as the error. A run that failed to measure is not a run too slow to
    have a delay, so {"slow": True} must not be what the run's stat line says."""
    from host.cranklevel import stopstate

    class Eng:
        def log(self, *args: object) -> None:
            pass

    class Run:
        buf = [(float("nan"), [0.0] * 6, [0.0] * 6), (1.0, [0.0] * 6, [0.0] * 6)]
        stat: dict[str, object] | None = None
        settled: object = "not yet"

        def settle(self, stat: dict[str, object] | None = None) -> None:
            self.settled = stat

    run = Run()
    stopstate.run_stat(Eng(), run)
    got = run.stat
    assert got is not None and set(got) == {"error"}, got
    err = got["error"]
    assert isinstance(err, str) and "ValueError" in err, got
    assert run.settled is None
