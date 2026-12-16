"""The stop paths hold R only for their O(1) part (#230, round 22): the Stop verb, the tick's abnormal stop, the whole-turn fold's stop and the board record's end,
each with a slow G474 reply or a stalled log file. The measuring is tests/rhold_box.py; the calibration writers are tests/test_r_hold_all_writers.py."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calwrites, trimsettle
from host.calrun.boardrec import Record
from host.cranklevel import rigfold
from host.safety import powerview
from host.session import powerverb, scriptverb
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank writers use)
from tests.test_zero_lock_hold import (
    emu,  # noqa: F401 (emu: the fixture)
)

from tests.rhold_box import crank_engine, measure, report


STOP_STALL_S = 0.3  # a slow G474 reply (REPLY_TIMEOUT is 0.5 s) or a stalled log file, each for this long


def _stop_live(e):
    """What the Stop verbs read of the served session on the crank rig: the engine (`crank`). The admission and the end are not reached when
    the lock is free (the verbs' fast path)."""
    return SimpleNamespace(crank=e, stops=None, end=None, _out=lambda msg: None)


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize(("verb", "stall"), [("power", "reply"), ("power", "log"), ("script", "log")])
def test_stop_verb_holds_r_for_its_o1_part(tmp_path, monkeypatch, verb, stall):
    """A Stop's state is O(1) under R; the G474 stop (its reply wait) and every event-log line run after R is released (#267). A trim ramp is
    under way, so the Stop also settles a zero: its store write and its log are outside R too (#254)."""
    e = crank_engine(tmp_path, monkeypatch, "on")
    e.settle = trimsettle.settle_trim  # (the hub's injection, realbuild)
    calwrites.trim(
        e, 0, 2.0
    )  # a trim ramp under way, half way: the command has moved off the reading the trim started from
    with e.lock:
        e.tick(e.clock.now(), e.m.status())  # the ramp's first tick starts its clock
        ramp = e.ramp_deg
        assert ramp is not None, "the trim ramp is under way"
        ramp["t0"] -= ramp["T"] / 2
        e.tick(e.clock.now(), e.m.status())
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    monkeypatch.setattr(
        powerview, "crank", lambda eng, now: powerview.View("on", (), False, 0)
    )  # (the power rules' view: a machine on, none failed)
    if stall == "reply":
        real_power = e.m.power

        def slow_power(action, leg=None):
            if action == "stop":
                time.sleep(STOP_STALL_S)
            return real_power(action, leg)

        e.m.power = slow_power
    else:
        real_add = e.s.log.add

        def slow_add(*a, **k):
            time.sleep(STOP_STALL_S)
            return real_add(*a, **k)

        e.s.log.add = slow_add
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live: "crank-level")
    live = _stop_live(e)

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    def run():
        if verb == "power":
            return powerverb.power(live, {"type": "power", "action": "stop"})
        return scriptverb.stop_script(live, None, {})

    longest, p99, n, takes, _out = measure(lock, run)
    report(f"{verb}_stop_{stall}_stall", longest, p99, n, takes)
    assert e.ramp_deg is None, "the Stop left the trim ramp running"
    if verb == "power":
        assert e.c_deg is None, "the power Stop did not stop the machine"


# ---- the tick's own abnormal Stop (#269): a leg reads past its limit, the tick stops the machine under R ----------------------------------


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("stall", ["reply", "log"])
def test_tick_abnormal_stop_holds_r_for_its_o1_part(tmp_path, monkeypatch, stall):
    """The tick's breach (a leg 20 deg off its command, past HOLD_ERR) stops the machine: its state is O(1) under R, and the G474 stop and the
    event-log lines run on the engine's stop worker after R is released. The tick still sends its held command meanwhile (never a setpoint)."""
    e = crank_engine(tmp_path, monkeypatch, "on")
    e.m.q = np.radians(np.full(6, 20.0))  # the legs read 20 deg, the command is 0: the first tick is a breach
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    if stall == "reply":
        real_power = e.m.power

        def slow_power(action, leg=None):
            if action == "stop":
                time.sleep(STOP_STALL_S)
            return real_power(action, leg)

        e.m.power = slow_power
    else:
        real_add = e.s.log.add

        def slow_add(*a, **k):
            time.sleep(STOP_STALL_S)
            return real_add(*a, **k)

        e.s.log.add = slow_add

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    def run():
        with e.lock:
            e.tick(e.clock.now(), e.m.status())
        assert e.c_deg is None and e.held_deg is not None, "the breach did not stop the machine"
        assert e.tails is not None and e.tails.wait(10), "the stop's I/O never ran"

    longest, p99, n, takes, _out = measure(lock, run)
    report(f"tick_abnormal_stop_{stall}_stall", longest, p99, n, takes)
    assert "stop" in e.m.calls, "the G474 stop never went out"
    assert e.task.startswith("stopped:"), e.task


# ---- the whole-turn fold's Stop (#270): the tick's fold stops the machine under R, its I/O runs after R, and the relabel waits for that I/O ----


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("stall", ["reply", "log"])
def test_fold_stop_holds_r_for_its_o1_part(tmp_path, monkeypatch, stall):
    """The fold's Stop (its state O(1) under R; the G474 stop and the log lines on the stop worker, #270), then the relabel: it must see the
    machine stopped, so it runs after the stop's I/O, never before it."""
    e = crank_engine(tmp_path, monkeypatch, "on")
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    relabel_saw_stop: list[bool] = []
    real_persist = e.persist_zero

    def persist(eng, legs, theta):
        relabel_saw_stop.append("stop" in e.m.calls)
        assert real_persist is not None, "the crank engine has a zero writer (calwrites.fold_zero_apply)"
        return real_persist(eng, legs, theta)

    e.persist_zero = persist
    if stall == "reply":
        real_power = e.m.power

        def slow_power(action, leg=None):
            if action == "stop":
                time.sleep(STOP_STALL_S)
            return real_power(action, leg)

        e.m.power = slow_power
    else:
        real_add = e.s.log.add

        def slow_add(*a, **k):
            time.sleep(STOP_STALL_S)
            return real_add(*a, **k)

        e.s.log.add = slow_add
    rev0 = e.s.calib.rev

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    def run():
        with e.lock:
            rigfold.fold_zero(e, [0])
        assert e.tails is not None and e.tails.wait(10), "the fold's stop I/O never ran"
        rigfold.wait(e)
        return e.s.calib.rev

    longest, p99, n, takes, rev = measure(lock, run)
    report(f"rigfold_fold_stop_{stall}_stall", longest, p99, n, takes)
    assert relabel_saw_stop == [True], f"the relabel ran before the Stop's I/O went out: {relabel_saw_stop}"
    assert rev > rev0, f"the fold wrote nothing: rev {rev0} -> {rev}"


# ---- the board record's end (#274): at pose 0 the legs are released, away from it they are stopped (host/calrun/boardrec.py Record.run) ----


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize(
    ("case", "stall"), [("release", "reply"), ("release", "log"), ("stop", "reply"), ("stop", "log")]
)
def test_board_record_end_holds_r_for_its_o1_part(tmp_path, monkeypatch, case, stall):
    """The record's end under its loop lock: a release at pose 0 (its state O(1) under R; the G474 release and the run's end line after R, #274),
    or a stop away from pose 0 (#270). The release's run end is written only while a run is live, so the release case has one (a stub run)."""
    e = crank_engine(tmp_path, monkeypatch, "on")
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    if case == "release":
        e.run = SimpleNamespace(
            end=lambda *a, **k: True, prog=0, file=None, tape_error=None
        )  # a live run: its end line is written
    action = "release" if case == "release" else "stop"
    if stall == "reply":
        real_power = e.m.power

        def slow_power(act, leg=None):
            if act == action:
                time.sleep(STOP_STALL_S)
            return real_power(act, leg)

        e.m.power = slow_power
    else:
        real_add = e.s.log.add

        def slow_add(*a, **k):
            time.sleep(STOP_STALL_S)
            return real_add(*a, **k)

        e.s.log.add = slow_add
    here = e.th_now()
    th0 = here.copy() if case == "release" else here + 10.0  # at pose 0 (release), or 10 deg off it (stop)

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    def run():
        rec = Record(
            name="board",
            eng=e,
            lock=e.lock,
            camd=lambda path: {"ok": True},
            th_pose0=th0,
            blocks=[],
            poses=0,
            scale=0.5,
            calib_rev=None,
            rig_sha=None,
            dir=tmp_path / "board" / "board",
            epoch=0,
        )
        rec.run()
        assert e.tails is not None and e.tails.wait(10), "the record's I/O never ran"
        return rec.ended

    longest, p99, n, takes, ended = measure(lock, run)
    report(f"board_record_{case}_{stall}_stall", longest, p99, n, takes)
    assert ended == ("done" if case == "release" else "away"), ended
    assert action in e.m.calls, f"the G474 {action} never went out"
    if case == "release":
        assert e.c_deg is None and e.ramp_deg is None, "the release left a command"
    else:
        assert e.task.startswith("stopped:"), e.task
