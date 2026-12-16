"""Every writer and tick-side path of the calibration and the re-zero holds the runner's lock R only for its O(1) part (#230, round 22).

The writers, each measured on its own run: the longest single R hold must stay under HOLD_MAX_S (50 ms: a tick stall over that faults the
G474), and the 800 Hz tick, taking R once a millisecond while the writer runs, must wait under the same bound at p99.

Platform (the emulator): platform zero (calwrites.platform_zero), landing zero (calwrites.zero_from_truth), vision apply (visionzero),
platform trim and its save (caltrim.trim), the re-zero (rezero.rezero), the zero check (zerocheck.run).
Crank (the engine stub, the store write slowed to a disk stall): trim, current, settle (trimsettle.settle_trim, the Stop's writer), the skip
the whole-turn fold (rigfold.fold_zero).

Not measured here: the board record (host/calrun/boardrec.py). It writes no calibration state; its R holds are the engine's calls under its
own loop lock, which the record's tests cover. Setup for a writer (a zero to check, a ramp to settle) runs before the recorder is installed,
so only the writer's own holds are counted."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from host.calrun import calcurrent, calwrites, trimsettle
from host.cranklevel import rigfold
from host.cal.calstore import CalStore
from host.calrun import zerocheck
from host.calrun.zerocheck import pending
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank writers use)
from tests.test_zero_lock_hold import (
    FakeVC,
    make_live,
    platform_trim,
    platform_zero,
    rezero_direct,
    vision_apply,
    emu,  # noqa: F401 (emu: the fixture)
)

from tests.rhold_box import crank_engine, measure, report


def _noop(s, live) -> None:
    pass


def _landing_zero(s, live):
    return calwrites.zero_from_truth(
        s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch
    )


def _check_setup(s, live) -> None:
    """A zero to check: a platform zero that changes the stored zero makes one unverified (one that writes it back unchanged keeps the verdict); the
    check must find it pending (else the measure proves nothing)."""
    CalStore(Path(os.environ["SP2_CALIBRATION"])).update(
        "host:rezero",
        "a stored zero off by a little",
        lambda d: d["zero"].__setitem__(0, d["zero"][0] + 1e-3),
        create=True,
    )
    s.calib = replace(
        s.calib, rev=CalStore(Path(os.environ["SP2_CALIBRATION"])).rev()
    )  # (the session is the writer that loaded this file: one calibration, session and machine)
    platform_zero(s, live)
    assert pending(CalStore(Path(os.environ["SP2_CALIBRATION"])).read()) is not None, "no zero pending its check"


def _zero_check(s, live):
    return zerocheck.run(FakeVC(live, 0.0))


PLATFORM = {
    "platform_zero": (_noop, platform_zero),
    "landing_zero": (_noop, _landing_zero),
    "vision_apply": (_noop, vision_apply),
    "platform_trim": (_noop, platform_trim),
    "rezero_direct": (_noop, rezero_direct),
    "zero_check": (_check_setup, _zero_check),
}


@pytest.mark.parametrize("name", sorted(PLATFORM))
def test_platform_writer_holds_r_for_its_o1_part(emu, name):  # noqa: F811 (emu: the fixture)
    s = emu
    live = make_live(s)
    setup, run = PLATFORM[name]
    setup(s, live)

    def lock(new):
        if new is None:
            return s.runner.lock
        s.runner.lock = new
        return new

    longest, p99, n, takes, _out = measure(lock, lambda: run(s, live))
    report(name, longest, p99, n, takes)


# ---- crank ----------------------------------------------------------------------------------------------------------------------------------


def _crank_trim_setup(e) -> None:
    calwrites.trim(e, 0, 2.0)  # a trim leaves a ramp for the Stop to settle


def _crank_settle(e):
    """The Stop's settle as the Stop runs it (powerverb._stop_state): staged under the engine's lock, then saved after it is released (#254)."""
    with e.lock:
        pend = trimsettle.settle_trim(e)
    if pend:
        pend.save()
    return bool(pend)


def _crank_fold(e):
    """The whole-turn fold starts on the tick, under the engine's lock: only its Stop runs there (rigfold.fold_zero's docstring). Its relabel
    runs on the fold's worker, outside the lock (#255), so the test waits for the worker, as the tick would not. Returns the calibration rev
    it left, so the test can see that the fold wrote."""
    with e.lock:
        rigfold.fold_zero(e, [0])
    rigfold.wait(e)
    return e.s.calib.rev


CRANK = {
    "crank_trim": ("on", None, lambda e: calwrites.trim(e, 0, 2.0)),
    "crank_current": ("off", None, lambda e: calcurrent.write(e.s, e.m, e.lock, [1000.0] * 6)),
    "crank_settle": ("on", _crank_trim_setup, _crank_settle),
    "rigfold_fold": ("on", None, _crank_fold),
}


# (#254 fixed: the Stop's settle is staged under R and its store write runs after R is released; #255: the whole-turn fold's relabel runs on
# its worker outside R, and the fold's R part is its Stop, O(1))


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("name", sorted(CRANK))
def test_crank_writer_holds_r_for_its_o1_part(tmp_path, monkeypatch, name):
    state, setup, run = CRANK[name]
    e = crank_engine(tmp_path, monkeypatch, state)
    if setup is not None:
        setup(e)

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    rev0 = e.s.calib.rev
    longest, p99, n, takes, out = measure(lock, lambda: run(e))
    report(name, longest, p99, n, takes)
    if name == "crank_settle":
        assert out is True, f"the settle found no trim ramp under way: {out!r}"
    if name == "rigfold_fold":
        assert out > rev0, f"the fold wrote nothing: rev {rev0} -> {out}"


# ---- the Stop verbs (#267): the power Stop and the script Stop, through their real handlers (host/session/powerverb.py, scriptverb.py) ----
