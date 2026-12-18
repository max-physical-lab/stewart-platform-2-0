"""The bench's pure modules (host/analysis): runstat on signals of known delay and on a real recorded run, the run file and its command
hash, the start checks and error gates, one run's progress, and the gap table. No machine."""

import gzip
import json
import os
import re
from pathlib import Path

import numpy as np
import pytest

from host.tapes import tape, tapestat
from host.analysis import gap
from host.session.scriptrun import EASE, ScriptRun
from host.base.refused import Refused
from host.base.rigdata import HOLD_ERR, RAMP_ERR, RUN_PEAK
from host.rules.admit import err_limit, parse_start, size_run
from host.rules.rigmap import to_crank, to_target

REAL = str(
    Path(__file__).parent / "fixtures" / "legs_realrun.jsonl.gz"
)  # run-20261128-002810 of the real bench (ticks rounded to 1e-4 deg)
TH0 = np.full(6, 16.0)


def signals(delays_ms, dt=0.005, T=6.0, seed=1):
    """A command that moves every leg at a different pace, and the reads that lag it by `delays_ms` (per leg), at jittered ticks."""
    rng = np.random.default_rng(seed)
    t = np.cumsum(np.full(int(T / dt), dt) + rng.uniform(-3e-4, 3e-4, int(T / dt)))
    cmd = np.stack(
        [
            16 + 12 * np.sin(2 * np.pi * (0.4 + 0.15 * i) * t) + 4 * np.sin(2 * np.pi * (1.1 + 0.2 * i) * t + i)
            for i in range(6)
        ],
        1,
    )
    fine = np.arange(-0.1, t[-1] + 0.1, 0.0005)
    full = np.stack(
        [
            16 + 12 * np.sin(2 * np.pi * (0.4 + 0.15 * i) * fine) + 4 * np.sin(2 * np.pi * (1.1 + 0.2 * i) * fine + i)
            for i in range(6)
        ],
        1,
    )
    read = np.stack([np.interp(t - delays_ms[i] * 1e-3, fine, full[:, i]) for i in range(6)], 1)
    return t, cmd, read


@pytest.mark.parametrize("delay", [0.0, 3.4, 12.7, 41.0])
def test_runstat_recovers_a_known_delay(delay):
    t, cmd, read = signals([delay] * 6)
    r = tapestat.stat(t, cmd, read)
    assert not r["slow"] and abs(r["delay_ms"] - delay) < 0.2
    assert (
        r["rms"] < 0.15
    )  # what is left once the delay is taken out (the edges: before the first tick the command is its first value)


def test_runstat_means_the_legs_and_reports_each():
    ds = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    r = tapestat.stat(*signals(ds))
    assert abs(r["delay_ms"] - 12.5) < 0.2
    assert all(abs(a - b) < 0.3 for a, b in zip(r["delay_leg_ms"], ds, strict=True))


def test_runstat_output_keys_and_slow_runs():
    t, cmd, read = signals([8.0] * 6)
    assert set(tapestat.stat(t, cmd, read)) == {
        "slow",
        "n",
        "peak",
        "delay_ms",
        "delay_leg_ms",
        "delay_legs",
        "rms",
        "rms_leg",
        "max",
        "bias",
        "unread_leg",
    }
    assert tapestat.stat(t[:10], cmd[:10], read[:10]) == {"slow": True, "n": 10}
    r = tapestat.stat(t, 16 + 0.001 * (cmd - 16), read)  # peak below 10 deg/s: no identifiable delay
    assert r["slow"] and set(r) == {"slow", "n", "peak"}


def test_runstat_of_the_recorded_real_run_is_its_own_stat_line():
    rec = tape.read(REAL)
    assert rec.stat is not None and len(rec.ticks) == 2031
    now = tapestat.stat_of(rec)
    assert set(now) - set(rec.stat) == {"delay_legs", "unread_leg"} and set(rec.stat) <= set(
        now
    )  # the recording's stat line predates both delay_legs and unread_leg (#1386)
    assert now["unread_leg"] == [0] * 6  # (every leg read on every tick of it)
    assert (
        abs(now["delay_ms"] - rec.stat["delay_ms"]) < 0.05 and 12.0 < now["delay_ms"] < 13.5
    )  # (the fixture's ticks are rounded)
    assert abs(now["rms"] - rec.stat["rms"]) < 1e-4 and abs(now["max"] - rec.stat["max"]) < 1e-3


def test_command_is_the_executed_path_and_its_hash_is_its_identity():
    rec = tape.read(REAL)
    c = tapestat.command(rec)
    assert c.shape == (2842, 6) and np.allclose(
        c[0], 16.0, atol=1e-3
    )  # (the final sample is kept: the path's last tick is its end)
    h = tapestat.recording_hash(rec)
    assert re.fullmatch("[0-9a-f]{40}", h) and h == tape.command_hash(c)
    assert tape.command_hash(c + 2e-6) != h and tape.command_hash(c.copy()) == h  # (a hash to 1e-6 deg)
    half = c[::2]  # the same path at another spacing: resampled to DT
    assert tape.command_hash(half, 2 * tape.REPLAY_DT) != h and len(half) > 1000


def test_a_traj_run_hashes_the_trajectory_it_was_given(tmp_path):
    traj = np.stack([16 + np.linspace(0, 5, 11)] * 6, 1)
    st = parse_start({"mode": "traj", "traj": traj.tolist(), "dt": 0.005, "peak": 600}, TH0)
    run = ScriptRun.for_start(st, 0.05)
    run.begin(1.0, TH0, str(tmp_path), machine="emu", scale=1.0, hz=200.0)
    run.end("aborted", "test", 1.1)
    assert run.settle(10)  # the writer thread writes the file: wait for it before reading
    rec = tape.read(str(run.file))
    assert (
        rec.header["cmd_sha1"] == tape.command_hash(traj) == tapestat.recording_hash(rec)
        and rec.header["machine"] == "emu"
    )
    lab = "ab" * 20  # a replay labels its traj with the hash of the run it replays
    run2 = ScriptRun.for_start(
        parse_start({"mode": "traj", "traj": traj.tolist(), "dt": 0.005, "peak": 600, "cmd_sha1": lab}, TH0), 0.05
    )
    run2.begin(1.0, TH0, str(tmp_path), machine="emu", scale=1.0, hz=200.0)
    run2.end("done", "", 1.1)
    assert run2.settle(10)
    assert tape.read(str(run2.file)).header["cmd_sha1"] == lab and run2.file != run.file  # (same second: its own file)


def test_run_files_are_never_overwritten(tmp_path):
    a, b = tape.RunWriter.create(str(tmp_path), "S"), tape.RunWriter.create(str(tmp_path), "S")
    a.close()
    b.close()
    assert sorted(os.listdir(tmp_path)) == ["run-S-2.mcap", "run-S.mcap"]


# ---- the start checks ----


def traj(n=50, d=4.0, dt=0.005, th0=16.0):
    return {
        "mode": "traj",
        "traj": (th0 + d * np.linspace(0, 1, n)[:, None] * np.ones(6)).tolist(),
        "dt": dt,
        "peak": 600,
    }


@pytest.mark.parametrize(
    "change, why",
    [
        ({"dt": 0.0005}, "dt 0.002"),
        ({"dt": 0.5}, "dt 0.002"),
        ({"traj": [[16.0] * 6] * 2}, "N >= 3"),
        ({"traj": [[16.0] * 5] * 5}, "N x 6"),
        ({"traj": [[16.0] * 6] * 4 + [[101.0] * 6]}, "outside 0..100"),
        ({"traj": [[float("nan")] * 6] * 5}, "N x 6"),
        ({"traj": [[20.0] * 6] * 5}, "starts 4.00 deg from where the legs are"),  # (arrive at its start first)
        ({"peak": 5}, "traj peak speed"),
        ({"mode": "spin"}, "arrive, roundtrip or traj"),
        ({"peak": -1}, "traj peak speed"),
        ({"cmd_sha1": "xyz"}, "40 hex"),
    ],
)
def test_traj_validation_refuses(change, why):
    with pytest.raises(Refused, match=why):
        parse_start({**traj(), **change}, TH0)


def test_traj_validation_accepts_a_good_one_and_the_speed_cap_is_the_smaller_bound():
    st = parse_start(traj(), TH0)  # 4 deg over 49 samples of 5 ms: 16 deg/s
    assert (
        st.mode == "traj"
        and st.traj is not None
        and st.dt == 0.005
        and np.allclose(st.to, 20.0)
        and size_run(st, TH0) == pytest.approx(0.245)
    )
    with pytest.raises(Refused, match="traj peak speed"):
        parse_start({**traj(), "peak": 15.0}, TH0)  # 16 deg/s > the asked peak (15)
    fast = traj(5, 20.0, 0.002)  # 20 deg over 4 samples of 2 ms: 2500 deg/s: over RUN_PEAK however high the asked peak
    with pytest.raises(Refused, match=f"> {RUN_PEAK:g}"):
        parse_start({**fast, "peak": 1e6}, TH0)


def test_cosine_runs_are_sized_and_refused():
    st = parse_start({"mode": "arrive", "to": 46.0, "peak": 60}, TH0)
    assert size_run(st, TH0) == pytest.approx(30 * np.pi / 60 / 2)
    assert size_run(parse_start({"mode": "roundtrip", "to": 46.0, "peak": 60}, TH0), TH0) == pytest.approx(
        30 * np.pi / 60
    )
    with pytest.raises(Refused, match="already there"):
        size_run(parse_start({"mode": "arrive", "to": 16.02, "peak": 60}, TH0), TH0)
    with pytest.raises(Refused, match=f"> {RUN_PEAK:g}"):
        size_run(parse_start({"mode": "arrive", "to": 46.0, "peak": 601}, TH0), TH0)
    for bad in (
        {"to": "x", "peak": 5},
        {"to": [1, 2], "peak": 5},
        {"peak": 5},
        {"to": 5, "peak": 0},
        {"to": 5, "peak": 5, "gate": 0},
        {"to": float("inf"), "peak": 5},
    ):
        with pytest.raises(Refused, match="numbers"):
            parse_start({"mode": "arrive", **bad}, TH0)


def test_error_gates():
    assert (
        err_limit((), 0, None, None) == HOLD_ERR
        and err_limit([2], 2, None, None) == RAMP_ERR
        and err_limit([2], 3, "done", None) == HOLD_ERR
    )
    assert err_limit((), 0, "arming", None) == HOLD_ERR  # (a run not yet commanded holds)
    for phase in ("running", "pausing", "paused"):
        assert err_limit((), 0, phase, None) is None  # a run's error is recorded, never a gate...
        assert err_limit((), 0, phase, 2.5) == 2.5  # ...unless it asked for one


def test_theta_and_crank_are_inverse():
    for i in range(6):
        for th in (0.0, 16.0, 47.3, 95.0):
            assert to_target("crank", to_crank("crank", np.full(6, th)))[i] == pytest.approx(th)


# ---- one run's progress ----


def test_run_eases_in_pauses_and_resumes(tmp_path):
    st = parse_start({"mode": "arrive", "to": 46.0, "peak": 20}, TH0)  # 4.7 s long
    run = ScriptRun.for_start(st, size_run(st, TH0))
    run.begin(0.0, TH0, str(tmp_path), machine="emu", scale=1.0, hz=200.0)
    th, task = run.step(0.0)
    assert np.allclose(th, TH0) and run.phase == "running" and task.startswith("run 0.0/")
    t = 0.0
    assert run.rate == 1.0  # a run starts at full rate (the path is at rest at its ends by its shape: no ease in)
    while t < 1.0:
        t += 0.005
        run.step(t)
    assert run.rate == pytest.approx(1.0) and run.prog == pytest.approx(1.0, abs=0.01)  # 1 s of path in 1 s of wall
    run.want = False
    for _ in range(int(EASE / 0.005) + 5):
        t += 0.005
        th, task = run.step(t)
    assert run.phase == "paused" and "paused" in task
    p = run.prog
    run.step(t + 1.0)
    assert run.prog == p  # holding
    run.want = True
    run.step(t + 1.01)
    assert run.phase == "running"
    while run.prog < run.dur:
        t += 0.05
        th, task = run.step(t + 1.0)
    assert np.allclose(th, 46.0) and task == "run done"
    run.end("done", "", t)
    assert not run.end("aborted", "late", t) and run.phase == "done"  # (an ended run is not ended twice)


# ---- the gap table ----


def variant(tmp_path, name, scale=1.0, shift=0.0, machine=None):
    """The fixture with its reads stretched (a different tracking error) and/or its command shifted (another command)."""
    out = []
    with gzip.open(REAL, "rt") as f:
        for ln in f:
            d = json.loads(ln)
            if d["kind"] == "tick":
                d["theta_read"] = [16 + (x - 16) * scale for x in d["theta_read"]]
                d["theta_cmd"] = [x + shift for x in d["theta_cmd"]]
            elif d["kind"] == "stat":
                continue  # (the engine's stat line is not copied: gap computes one, marked *)
            elif d["kind"] == "header" and machine:
                d["machine"] = machine
            out.append(json.dumps(d))
    p = tmp_path / name
    p.write_text("\n".join(out) + "\n")
    return str(p)


def test_gap_table_ledger_and_the_same_command_warning(tmp_path, capsys):
    b = variant(tmp_path, "run-B.jsonl", scale=1.05, machine="emu")
    c = variant(tmp_path, "run-C.jsonl", shift=0.3, machine="emu")
    led = str(tmp_path / "sub" / "ledger.jsonl")
    assert gap.main([REAL, b, c, "--ledger", led]) == 0
    cap = capsys.readouterr()
    lines = cap.out.splitlines()
    assert (
        lines[0].split()[:3] == ["run", "machine", "peak"] and "run-B*" in lines[2] and "emu" in lines[2]
    )  # (B has no stat line: computed)
    assert "vs legs_realrun" in lines[3] and "run-C*" in lines[4]
    warn = [x for x in cap.err.splitlines() if x.startswith("WARNING")]
    assert len(warn) == 1 and "run-C" in warn[0] and "run-B" not in warn[0]  # B has the first's command, C does not
    assert "NOTE: run-B: drops unknown (tape/0)" in cap.err  # (the variants are tape/0 files: their drops are not said)
    rows = [json.loads(x) for x in open(led)]
    assert (
        [r["run"] for r in rows] == ["legs_realrun", "run-B", "run-C"]
        and rows[1]["machine"] == "emu"
        and rows[0]["machine"] is None
    )
    assert (
        rows[0]["cmd_sha1"] == rows[1]["cmd_sha1"] != rows[2]["cmd_sha1"]
        and rows[0]["date"].startswith("2026-11-2")
        and rows[0]["stat"]["slow"] is False
    )
    gap.main([REAL, b, "--ledger", led])  # again: nothing is added twice
    assert len(open(led).readlines()) == 3 and "0 new" in capsys.readouterr().out


def test_gap_difference_is_each_run_minus_the_first():
    s1 = {
        "slow": False,
        "peak": 90.0,
        "delay_ms": 12.0,
        "delay_leg_ms": [11.0, 13.0],
        "rms": 0.1,
        "max": 0.5,
        "bias": 0.0,
    }
    s2 = {**s1, "delay_ms": 11.0, "delay_leg_ms": [10.5, 11.5], "rms": 0.2}
    lines = tapestat.table([("a", "real", s1), ("b", "emu", s2), ("c", "emu", {"slow": True})])
    assert "-1.00" in lines[3] and "+0.100" in lines[3]  # delay -1.0 ms, spread -1.0, rms +0.1
    assert "too slow" in lines[4]


def test_loop_stats_count_overruns_and_keep_max_and_mean():
    from host.served.loopstats import LoopStats

    st = LoopStats(200.0)  # nominal 5 ms; an overrun is beyond 7.5 ms
    assert st.summary() == {
        "loop_ms_max": 0.0,
        "loop_ms_mean": 0.0,
        "overruns": 0,
        "loops": 0,
        "p99_ms": None,
        "p99_samples": 0,
    }
    for p in (0.005, 0.005, 0.0074, 0.0076, 0.012):  # 7.6 ms and 12 ms are overruns; 7.4 ms is not
        st.observe(p)
    s = st.summary()
    assert s["overruns"] == 2 and s["loops"] == 5
    assert s["loop_ms_max"] == pytest.approx(12.0) and s["loop_ms_mean"] == pytest.approx((5 + 5 + 7.4 + 7.6 + 12) / 5)


def test_loop_window_is_the_run_since_mark_and_life_is_kept():
    from host.served.loopstats import LoopStats

    st = LoopStats(200.0)
    st.observe(0.020)  # before the run: a 20 ms overrun
    st.mark()
    st.observe(0.005)
    st.observe(0.005)
    w = st.window()
    assert w["overruns"] == 0 and w["loops"] == 2 and w["loop_ms_max"] == pytest.approx(5.0)
    life = st.summary()
    assert life["overruns"] == 1 and life["loops"] == 3 and life["loop_ms_max"] == pytest.approx(20.0)
