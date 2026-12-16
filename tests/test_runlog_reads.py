"""A run's reads, aged: how old each drive's newest read was at each tick (`RunLog.read_ages`), how far the command moved while it aged and how far
the read stood from the command when it was taken (`RunLog.read_cranks`), and the `read` field of the score and the spikes tools/score_tapes.py names
from them. The runs are made by hand: a drive read every 20 ticks (100 ms), its angle the command's at the tick it was read (or off it)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from host.base import tracking
from tests.test_tape_export import served_run
from tools import score_tapes

N, DT, EVERY = 400, 0.005, 20


def run_of(follow_rad: float = 0.0):
    """A run whose command ramps 1 rad/s on every drive and whose reads come every EVERY ticks, each the command of its tick plus `follow_rad`."""
    base = served_run(N)
    t = base.tick_t[0] + np.arange(N) * DT
    sent = np.tile((t - t[0])[:, None], (1, 6))  # rad: 1 rad/s
    taken = (np.arange(N) // EVERY) * EVERY  # the tick each tick's newest read was taken at
    stamp = np.tile(taken[:, None] * DT + 7.0, (1, 6))  # (G474 s: moves only on a new read)
    read_q = sent[taken] + follow_rad
    return replace(base, tick_t=t, sent=sent, stamp=stamp, theta=np.full(N, 7.0 - t[0]), read_q=read_q)


def test_a_reads_age_is_the_time_since_it_was_taken():
    age = run_of().read_ages()
    assert age[0, 0] == pytest.approx(0.0, abs=1e-9)
    assert age[EVERY - 1, 3] == pytest.approx(
        (EVERY - 1) * DT
    )  # the tick before the next read: nearly a whole interval old
    assert age[EVERY, 3] == pytest.approx(0.0, abs=1e-9)
    assert np.array_equal(run_of().read_ages(np.array([EVERY - 1]))[0], age[EVERY - 1])


def test_a_read_that_is_late_is_the_lag_not_the_following():
    lag, follow = run_of().read_cranks(np.arange(N))
    k = (
        EVERY - 1
    )  # the command moved 1 rad/s for (EVERY - 1) ticks while the read aged; the read is the command of its own tick
    assert np.degrees((EVERY - 1) * DT) == pytest.approx(lag[k, 0])
    assert follow.max() == pytest.approx(0.0, abs=1e-9)


def test_a_drive_that_stood_off_its_command_is_the_following():
    lag, follow = run_of(follow_rad=0.2).read_cranks(np.arange(N))
    assert follow[EVERY, 0] == pytest.approx(np.degrees(0.2))  # read this tick: no lag, all following
    assert lag[EVERY, 0] == pytest.approx(0.0, abs=1e-9)


def test_a_drive_not_read_yet_has_no_age():
    run = run_of()
    late = (np.maximum((np.arange(N) // EVERY) * EVERY, 10) * DT + 7.0)[:, None] * np.ones(
        6
    )  # (the first read is taken at tick 10)
    run = replace(run, stamp=np.where(np.arange(N)[:, None] < 10, np.nan, late))
    lag, follow = run.read_cranks(np.arange(N))
    assert (
        np.isnan(run.read_ages()[:10]).all()
        and np.isnan(lag[:10]).all()
        and np.isnan(follow[:10]).all()
        and np.isfinite(follow[10:]).all()
    )


def test_the_score_reads_the_ages_against_the_limit():
    t = np.arange(0, 2, 0.1)
    pose, sp = np.zeros((len(t), 6)), np.zeros((len(t), 6))
    age = np.where(t < 1, 0.01, 0.3)
    sc = tracking.score(t, pose, sp, age=age, fresh_s=0.1, lag_deg=age * 100, follow_deg=np.full(len(t), 0.5))
    assert sc["read"]["limit_ms"] == 100.0 and sc["read"]["stale_share"] == 0.5
    assert (
        sc["read"]["age_ms"]["max"] == 300.0
        and sc["read"]["lag_deg"]["max"] == 30.0
        and sc["read"]["follow_deg"] == {"max": 0.5, "rms": 0.5}
    )
    assert "read" not in tracking.score(t, pose, sp)  # (no ages given: no field)
    bare = tracking.score(t, pose, sp, age=age, fresh_s=0.1)["read"]
    assert set(bare) == {"limit_ms", "age_ms", "stale_share"}


def test_one_stale_sample_in_a_long_window_is_not_rounded_away():
    """#764: 1 of 24000 samples (2 min at the recording's 200 Hz) is 0.0 at 4 places, and the score went unmarked."""
    n = 24000
    age = np.full(n, 0.01)
    age[n // 2] = 0.3
    still = np.zeros((n, 6))
    assert tracking.score(np.arange(n) / 200, still, still, age=age, fresh_s=0.1)["read"]["stale_share"] == 1e-4
    assert (
        tracking.score(np.arange(n) / 200, still, still, age=np.full(n, 0.01), fresh_s=0.1)["read"]["stale_share"]
        == 0.0
    )


def test_a_spike_is_a_late_read_when_the_command_moved_more_than_the_read_stood_off():
    run = run_of()
    t = (run.tick_t - run.tick_t[0]).tolist()
    pose = np.zeros((N, 6))
    pose[EVERY - 1, 0] = 9.0  # one sample 9 mm off, the tick before a read: its read is (EVERY - 1) ticks old
    doc = {
        "t": t,
        "base": [{"pose": p.tolist()} for p in pose],
        "extra": {"setpoint": np.zeros((N, 6)).tolist()},
        "meta": {},
    }
    (late,) = score_tapes.spikes(doc, run, n=1)
    assert (late["cause"], late["leg"], late["mm"]) == ("late read", 1, 9.0) and late["follow_deg"] == pytest.approx(
        0.0, abs=0.1
    )
    off = run_of(follow_rad=0.5)  # the same tick, but the drives stood 0.5 rad off their commands: not followed
    (lost,) = score_tapes.spikes(doc, off, n=1)
    assert lost["cause"] == "not followed"


def test_a_tape_that_cannot_be_read_is_a_row_that_says_so(tmp_path, monkeypatch):
    """A legs-run's tick line has no theta/sent/stamp: reading it as a script's raises KeyError (it did, outside the try, and stopped the scan)."""
    import gzip
    import json

    from host.served import tape_export

    path = tmp_path / "legs.tape.jsonl.gz"
    lines = [
        {"kind": "header", "name": "legs", "machine": "real", "run_kind": "legs-run"},
        {"kind": "tick", "t": 0.0},
        {"kind": "end"},
    ]
    path.write_bytes(gzip.compress("\n".join(json.dumps(x) for x in lines).encode()))
    doc = tmp_path / "doc.json"
    doc.write_text("{}")
    monkeypatch.setattr(tape_export, "export", lambda *a, **k: {"path": str(doc), "samples": 1, "tracking": {}})
    row = score_tapes.score_tape(path, tmp_path)
    assert row["score"] is None and row["error"].startswith("KeyError") and row["name"] == "legs"
