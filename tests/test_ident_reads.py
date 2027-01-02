"""hwc/motor/reads.py through `Run` (host/tapes/runlog.py): what a drive's read is, its rhythm, its age and whether it follows.

The real board's run (felix, 2026-11-25, 100 s of the servo stream, firmware's old read rotation): 74 % of its ticks looked like a
new read to `diff(read_t) > 0`, because `read_t = stamp − theta` and the clock fit's theta moves with every STATUS; the reads were 59.5 Hz,
the interval alternating 11 / 23 ms."""

import re

import numpy as np
import pytest

from hwc.motor import fwcfg
from host.base import machines
from hwc.motor import reads
from host.tapes.runlog import Health, RunLog

TICK = 1 / 800


def synthetic(n_s: float = 20.0, gaps=(0.011, 0.023), follow: bool = True) -> RunLog:
    """A run on 800 Hz ticks: leg 0 read at alternating `gaps` (G474 s), theta drifting on every tick; leg 1 repeats its angle from 10 s on when not `follow`."""
    t = np.arange(0, n_s, TICK)
    stamps = np.cumsum(np.resize(gaps, int(n_s / min(gaps)))) + 0.5
    # the newest read at or before each tick (G474 clock = host + 0.5)
    k = np.searchsorted(stamps, t + 0.5, side="right") - 1
    s0 = np.where(k >= 0, stamps[np.clip(k, 0, None)], np.nan)
    sent = 0.05 * np.sin(2 * np.pi * 1.0 * t)
    q0 = np.interp(s0, t + 0.5, sent)
    q1 = np.where(t < 10, q0, q0[np.searchsorted(t, 10)]) if not follow else q0
    stamp = np.column_stack([s0] * 6)  # (a drive that stops following still answers: new stamps, one angle)
    theta = 0.5 + np.cumsum(np.random.default_rng(0).normal(0, 2e-7, len(t)))  # every STATUS: a new theta
    q = np.column_stack([q0, q1] + [q0] * 4)
    return RunLog(
        t, np.repeat(sent[:, None], 6, 1), np.zeros((len(t), 6)), stamp, theta, q, np.zeros(0), [], Health.absent()
    )


def test_a_read_is_a_new_stamp_not_a_new_host_time():
    run = synthetic(follow=True)
    t, _ = run.reads(0)
    assert np.sum(np.diff(run.read_t[:, 0]) > 0) > 5 * len(t)  # the old identity: a tick in two is a "read"
    assert len(t) == len(np.unique(run.stamp[:, 0][np.isfinite(run.stamp[:, 0])]))  # the new one: each stamp once
    assert len(t) == pytest.approx(20 / 0.017, rel=0.01)


def test_cadence_is_the_boards_59hz_with_its_11_23_ms_pair():
    c = reads.cadence(synthetic().intervals_ms(0))
    assert c["hz"] == pytest.approx(1e3 / 17, abs=0.3)
    assert c["alternating"] > 0.99
    assert set(np.unique(np.round(synthetic().intervals_ms(0)))) == {11.0, 23.0}


def test_co_simulation_and_recorded_run_are_one_function():
    """A co-simulation's per-tick stamps go through the function a Run's intervals go through."""
    run = synthetic()
    got = reads.intervals_ms(run.stamp[:, 0], run.tick_t > run.tick_t[0] + 1.0)
    assert np.array_equal(got, run.intervals_ms(0))


def test_age_of_the_newest_read_is_the_gap_at_most():
    run = synthetic()
    assert run.stale(0) == 0.0  # 23 ms at most, the firmware's FW_READ_FRESH is 100 ms
    t, _ = run.reads(0)
    a = reads.ages(t, run.tick_t[run.tick_t > 1.0])
    assert np.nanmax(a) == pytest.approx(0.023, abs=TICK)
    assert run.stale(0, limit=0.015) > 0.2


def test_a_drive_that_was_never_read_has_no_age_not_an_error():
    """A recording where one drive gave no read at all (a dead bus): every export asks its ages (tape_export._tracking); np.where evaluates
    both branches, so the empty reads raised IndexError and the whole export failed."""
    a = reads.ages(np.array([]), np.array([0.0, 1.0, 2.0]))
    assert a.shape == (3,) and np.isnan(a).all()


def test_follow_stalls_replays_the_firmwares_check():
    ok, frozen = synthetic(follow=True), synthetic(follow=False)
    assert ok.follow_stalls(0) == [] and ok.follow_stalls(1) == []
    assert frozen.follow_stalls(0) == []
    hits = frozen.follow_stalls(1)
    assert (
        hits and 10.0 + reads.FOLLOW_WIN < hits[0] < 10.0 + reads.FOLLOW_WIN + 0.05
    )  # the window, then the first read after it


def test_follow_stalls_spares_a_lagged_drive_that_follows_a_swing():
    """#382 (12-05): a drive 0.1 s behind a ±0.29° 1.5 Hz swing reads within ±0.25° of its window's first read while it moves 0.44°:
    the reads' span is the rule, as the firmware's (fw_reads.c follow_check); a hung drive under the same swing still fires."""
    t = np.arange(0.0, 6.0, 1 / 800)
    sent = np.radians(0.29) * np.sin(2 * np.pi * 1.5 * t)
    lagged = np.zeros_like(sent)
    for i in range(1, len(t)):
        lagged[i] = lagged[i - 1] + (sent[i - 1] - lagged[i - 1]) * (1 - np.exp(-(t[i] - t[i - 1]) / 0.1))
    tr = t[::8]  # (reads every 10 ms)
    assert reads.follow_stalls(tr, lagged[::8], t, sent, *machines.FOLLOW_TRAVEL_DEG) == []
    assert reads.follow_stalls(tr, np.zeros_like(tr), t, sent, *machines.FOLLOW_TRAVEL_DEG)


def test_thresholds_are_the_firmwares():
    """The header's numbers, read independently of hwc/motor/fwcfg.py (its own parse of each #define line), match hwc.motor.reads."""
    # the follow thresholds are the machine's (machine.h); the window and freshness are the delivery's (fw_cfg.h)
    text = machines.HEADER.read_text() + fwcfg.CFG.read_text()
    got = {"FOLLOW_WIN": reads.FOLLOW_WIN, "READ_FRESH": reads.READ_FRESH}
    got.update((name, machines.const(name)) for name in ("FOLLOW_MOVE", "FOLLOW_SPAN"))
    for name, read in got.items():
        (value,) = re.findall(rf"^#define FW_{name} ([0-9.]+) ", text, re.M)
        assert read == float(value)
    from host.session.host import (
        AGE_MAX,
    )  # (host/session/host.py is stamped: its copy of FW_READ_FRESH is checked here, not changed)

    assert AGE_MAX == reads.READ_FRESH


def test_the_headers_constants_are_read_as_c_reads_them_and_the_rest_refused(tmp_path):
    cfg = tmp_path / "fw_cfg.h"
    cfg.write_text(
        "#define FW_A 0.3 /* s: a comment */\n#define FW_B 2e-3\n#define FW_C (FW_A * 2)\n#define FW_D 1/2\n#define FW_I 1.0/2\n"
        "#define FW_E 0.3f\n#define FW_F 7// c\n#ifndef FW_G\n#define FW_G\n#endif\n#define FW_J FW_FT(8)\n#define FW_K (int)FW_A\n"
        "#define FW_L (FW_M + 1)\n#define FW_M (FW_L)\n#define FW_N (1 + /* why */\n 2)\n"
    )
    got = [fwcfg.const(n, cfg) for n in ("A", "B", "C", "D", "I", "F")]
    assert got == [0.3, 2e-3, 0.6, 0.0, 0.5, 7.0]  # (1/2: C's int quotient)
    for bad in (
        "E",
        "G",
        "H",
        "J",
        "K",
        "L",
        "N",
    ):  # suffixed, empty, undefined, a macro call, a cast, a cycle, split over lines
        with pytest.raises(KeyError):
            fwcfg.const(bad, cfg)


def test_a_run_with_no_interval_does_not_crash():
    """607 ticks (lk_a1.npz): after the first second left out there is no interval: the cadence says so, it does not fail."""
    run = synthetic(n_s=0.76)
    assert len(run.tick_t) == 608 and all(len(x) == 0 for x in run.cadence())
    c = reads.cadence(np.zeros(0))
    assert c["n"] == 0 and np.isnan(c["hz"])
    assert "n     0" in reads.line("leg 0", np.zeros(0))


def test_a_g474_restart_is_a_new_read_with_no_negative_interval():
    """The G474 restarts: its stamp counts from 0 again. The read after it is new; no interval is taken across the restart."""
    stamp = np.r_[np.repeat([10.0, 10.011, 10.034], 5), np.repeat([0.004, 0.015, 0.038], 5)]
    assert reads.fresh(stamp).sum() == 6
    d = reads.intervals_ms(stamp)
    assert list(np.round(d, 3)) == [11.0, 23.0, 11.0, 23.0] and (d > 0).all()
    t = np.arange(len(stamp)) * 1e-3
    run = RunLog(
        t,
        np.zeros((len(t), 6)),
        np.zeros((len(t), 6)),
        np.repeat(stamp[:, None], 6, 1),
        np.zeros(len(t)),
        np.zeros((len(t), 6)),
        np.zeros(0),
        [],
        Health.absent(),
    )
    assert len(run.reads(0)[0]) == 6
