"""host/analysis/streamana.py and host/analysis/streamreplay.py (#390): a Stream's tape read back as its arrivals, ticks, ripple and follow;
the replay plays targets at their own spacing under one session recording."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from host.analysis import streamana, streamreplay
from host.tapes import tape
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run

HZ = 800.0


def _run(sent, t=None):
    from host.tapes.runlog import Health, RunLog

    n = len(sent)
    t = 100.0 + np.arange(n) / HZ if t is None else t
    return RunLog(
        t,
        sent,
        np.zeros((n, 6)),
        np.tile(np.arange(6) * 0.1, (n, 1)) + t[:, None],
        np.zeros(n),
        sent,
        np.zeros(0),
        [],
        Health.absent(),
        frame_truth_t=np.zeros(0),
        meta={},
        exact=True,
    )


def _tape(tmp_path, sent, arrivals, t=None):
    hdr = {
        "schema": tape.SCHEMA,
        "run_kind": "session",
        "channels": SCRIPT_CHANNELS,
        "machine": "emu",
        "scale": None,
        "hz": HZ,
    }
    ev = [{"t": t, "kind": "stream_in", "ask": a, "target": [x, 0, 0, 0, 0, 0]} for t, a, x in arrivals]
    return write_run(tmp_path / "s.tape.mcap", hdr, _run(sent, t), trim=None, loop=None, ended="done", events=ev)


def test_a_smooth_command_has_no_ripple_and_a_staircase_has_ripple(tmp_path):
    t = np.arange(int(3 * HZ)) / HZ
    smooth = np.radians(np.outer(np.sin(2 * np.pi * 0.5 * t), np.ones(6)))
    stairs = np.radians(np.outer(np.floor(t * 60) / 60, np.ones(6)) * 10)  # 10°/s held 60 times a second
    arr = [(100.0 + k / 60, k, 0.0) for k in range(120)]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    quiet, loud = (
        streamana.analyse(_tape(tmp_path / "a", smooth, arr)),
        streamana.analyse(_tape(tmp_path / "b", stairs, arr)),
    )
    assert quiet["sent"]["ripple"] < 1.0 < 100.0 < loud["sent"]["ripple"]


def test_arrivals_are_spaced_and_the_asks_the_host_never_took_are_counted(tmp_path):
    asks = [1, 2, 3, 5, 6, 9]  # 4, 7 and 8 never came (coalesced or refused)
    arr = [(100.0 + k / 60, a, 0.0) for k, a in enumerate(asks)]
    out = streamana.analyse(_tape(tmp_path, np.zeros((int(2 * HZ), 6)), arr))
    assert out["arrivals"]["n"] == 6 and out["arrivals"]["ask_gaps"] == 3
    assert out["arrivals"]["ms_p50_p95_max"][0] == pytest.approx(1e3 / 60, abs=1e-3)
    assert out["ticks"]["late"] == 0 and out["ticks"]["ms_p50_p99_max"][0] == pytest.approx(1e3 / HZ, abs=1e-3)
    json.dumps(out, default=float)  # one JSON line


def test_targets_without_an_ask_have_no_gap_count_not_a_zero(tmp_path):
    arr = [(100.0 + k / 60, None, 0.0) for k in range(6)]
    assert streamana.analyse(_tape(tmp_path, np.zeros((int(2 * HZ), 6)), arr))["arrivals"]["ask_gaps"] is None


def test_the_synthetic_hand_starts_at_rest_and_the_senders_keep_their_spacing():
    rng = np.random.default_rng(1)
    for kind in ("smooth", "flick"):
        assert np.allclose(streamreplay.hand(kind, np.array([0.0]), 1), 0.0)
    ts = streamreplay.sends("slider30", 3.0, rng)
    assert np.all(np.diff(ts) >= 0) and abs(np.median(np.diff(ts)) - 1 / 30) < 3e-3


def test_play_sends_every_target_in_order_inside_one_recording():
    sent = []
    c = SimpleNamespace(
        command=lambda m: sent.append(dict(m)),
        send=lambda m: sent.append(dict(m)),
        wait_recorded=lambda name, timeout: {"name": name, "path": "/runs/x.json"},
    )
    t = np.array([0.0, 0.01, 0.02])
    out = streamreplay.play(c, t, np.arange(18.0).reshape(3, 6), "r1", hold=0.0)
    assert [m["type"] for m in sent] == ["rec", "stream", "stream", "stream", "rec"]
    assert sent[0]["action"] == "start" and sent[-1]["action"] == "end" and sent[2]["target"][0] == 6.0
    assert [m["ask"] for m in sent if m["type"] == "stream"] == [
        1,
        2,
        3,
    ]  # counted, so ask_gaps can see what the inbox coalesced
    assert out["targets"] == 3 and out["path"] == "/runs/x.json"


def test_acceleration_is_read_on_the_ticks_own_spacing():
    """A constant 1000 deg/s² on jittered ticks (0.4-2 ms, as the emulator's) reads 1000, not the jitter (#390: read at the nominal
    rate, a tape read 26,289 deg/s² where the guard read 2,097)."""
    rng = np.random.default_rng(5)
    t = np.cumsum(rng.uniform(0.0004, 0.002, 2000))
    q = np.outer(0.5 * 1000.0 * t**2, np.ones(6))
    acc, jerk = streamana.accel(q, t)
    assert (
        np.allclose(acc, 1000.0, rtol=1e-6) and np.abs(jerk).max() < 0.1
    )  # (float cancellation: angles ~3e3 deg over ms steps)


def test_jerk_is_the_third_divided_difference_on_jittered_ticks():
    """A cubic's jerk is constant: on jittered ticks the divided differences read it exactly (the spacing of two accelerations is a third
    of the four ticks' span, not their middle spacing)."""
    rng = np.random.default_rng(7)
    t = np.cumsum(rng.uniform(0.0004, 0.002, 500))
    q = np.outer(1e4 * t**3, np.ones(6))  # jerk 6e4 deg/s³
    _, jerk = streamana.accel(q, t)
    assert np.allclose(jerk, 6e4, rtol=1e-4)


def test_a_tick_that_repeats_a_time_is_dropped_and_counted_not_read_as_infinite(tmp_path):
    """A loaded emulator's tape repeated a tick's time (9 of 6,801): the spacing 0 read an infinite acceleration and NaN statistics. Dropped
    the guard's way (host/safety/accel.py AccelGuard.push), a smooth command stays smooth and the drop is counted."""
    n = int(3 * HZ)
    t = 100.0 + np.arange(n) / HZ
    t[[700, 1500]] = t[[699, 1499]]  # two ticks stamped with the time before them
    sent = np.radians(np.outer(np.sin(2 * np.pi * 0.5 * (t - 100.0)), np.ones(6)))
    out = streamana.analyse(_tape(tmp_path, sent, [(100.0 + k / 60, k, 0.0) for k in range(120)], t))
    assert out["ticks"]["repeated"] == 2
    assert np.isfinite(out["sent"]["acc_max"]) and out["sent"]["ripple"] < 1.0


def test_analyse_reads_the_tape_once(tmp_path, monkeypatch):
    """#493: the run and the header come from one pass over the tape (RunLog.read_tape); analyse parsed the tape twice before."""
    p = _tape(tmp_path, np.zeros((int(2 * HZ), 6)), [(100.0 + k / 60, k, 0.0) for k in range(3)])
    reads, real = [], tape.read

    def counting(path, **kw):
        reads.append(path)
        return real(path, **kw)

    monkeypatch.setattr(tape, "read", counting)
    streamana.analyse(p)
    assert len(reads) == 1
