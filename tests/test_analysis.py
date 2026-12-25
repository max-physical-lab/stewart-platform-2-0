"""The bench's pure modules (host/analysis): runstat on signals of known delay and on a real recorded run, the run file and its command
hash, the start checks and error gates, and one run's progress. No machine."""

import os
import re
from pathlib import Path

import numpy as np
import pytest

from host.tapes import tape, tapestat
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


def test_run_files_are_never_overwritten(tmp_path):
    a, b = tape.RunWriter.create(str(tmp_path), "S"), tape.RunWriter.create(str(tmp_path), "S")
    a.close()
    b.close()
    assert sorted(os.listdir(tmp_path)) == ["run-S-2.mcap", "run-S.mcap"]


# ---- the start checks ----


def test_theta_and_crank_are_inverse():
    for i in range(6):
        for th in (0.0, 16.0, 47.3, 95.0):
            assert to_target("crank", to_crank("crank", np.full(6, th)))[i] == pytest.approx(th)
