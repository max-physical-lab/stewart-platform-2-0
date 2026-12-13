"""Every writer and tick-side path of the calibration and the re-zero holds the runner's lock R only for its O(1) part (#230, round 22).

The writers, each measured on its own run: the longest single R hold must stay under HOLD_MAX_S (50 ms: a tick stall over that faults the
G474), and the 800 Hz tick, taking R once a millisecond while the writer runs, must wait under the same bound at p99.

Platform (the emulator): platform zero (calwrites.platform_zero), landing zero (calwrites.zero_from_truth), vision apply (visionzero),
platform trim and its save (caltrim.trim), the re-zero (rezero.rezero), the zero check (zerocheck.run).
Crank (the engine stub, the store write slowed to a disk stall): trim, current, settle (trimsettle.settle_trim, the Stop's writer), the skip
path (calwrites.zero_apply with source skip, the write skipapply.apply ends in), the whole-turn fold (rigfold.fold_zero).

Not measured here: the board record (host/calrun/boardrec.py). It writes no calibration state; its R holds are the engine's calls under its
own loop lock, which the record's tests cover. Setup for a writer (a zero to check, a ramp to settle) runs before the recorder is installed,
so only the writer's own holds are counted."""

from __future__ import annotations

import math
import os
from dataclasses import replace
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calcurrent, calwrites, trimsettle
from host.calrun.boardrec import Record
from host.cranklevel import rigfold
from host.safety import powerview
from host.session import powerverb, scriptverb
from host.cal import calib as calibio
from host.cal.calstore import CalStore
from host.calrun import zerocheck
from host.calrun.zerocheck import pending
from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank writers use)
from tests.test_calwrites import Machine, engine
from tests.test_zero_lock_hold import (
    HOLD_MAX_S,
    TICKS,
    Measured,
    Suspensions,
    FakeVC,
    make_live,
    platform_trim,
    platform_zero,
    rezero_direct,
    vision_apply,
    emu,  # noqa: F401 (emu: the fixture)
)

CRANK_STALL_S = 0.3  # a disk stall of the store write (as the file lock's p99 under load: host/cal/calstore.py)


def _measure(lock_setter, run) -> tuple[float, float, int, int, object]:
    """Run `run()` with a recorder on the runner's lock and a tick taking it every millisecond: (longest R hold, tick wait p99, ticks,
    the writer's own R takes, what run() returned). The writer's takes are the holds beyond the tick's own: a writer that never takes R
    proves nothing about R, so it fails."""
    rec = Measured(lock_setter(None))
    lock_setter(rec)
    waits: list[float] = []
    done = threading.Event()

    def tick() -> None:
        for _ in range(TICKS):
            t0 = time.perf_counter()
            with rec:
                pass
            waits.append(Suspensions.get().charged(t0, time.perf_counter()))
            time.sleep(0.001)
        done.set()

    th = threading.Thread(target=tick, daemon=True)
    th.start()
    out = None
    try:
        out = run()
    finally:
        done.wait(60)
        th.join(timeout=30)
        lock_setter(rec.inner)
    longest = max(rec.holds or [0.0])
    p99 = float(np.percentile(waits, 99)) if waits else math.inf
    return longest, p99, len(waits), len(rec.holds) - len(waits), out


def _report(name: str, longest: float, p99: float, n: int, takes: int) -> None:
    print(f"\n{name}: longest R hold {longest * 1000:.1f} ms, tick wait p99 {p99 * 1000:.1f} ms, n={n}, writer takes of R={takes}")
    assert takes >= 1, f"{name} never took R: the measure proves nothing"
    assert longest < HOLD_MAX_S, f"{name} holds R for {longest * 1000:.0f} ms (the tick stalls over {HOLD_MAX_S * 1000:.0f} ms)"
    assert p99 < HOLD_MAX_S, f"{name}: the tick waited {p99 * 1000:.0f} ms at p99 for R"


# ---- platform ------------------------------------------------------------------------------------------------------------------------------


def _noop(s, live) -> None:
    pass


def _landing_zero(s, live):
    return calwrites.zero_from_truth(s, [0], None, s.calib.rev, False, "landing", 10.0, None, stops=live.stops, epoch=live.stops.epoch)


def _check_setup(s, live) -> None:
    """A zero to check: a platform zero that changes the stored zero makes one unverified (one that writes it back unchanged keeps the verdict); the
    check must find it pending (else the measure proves nothing)."""
    CalStore(Path(os.environ["SP2_CALIBRATION"])).update(
        "host:rezero", "a stored zero off by a little", lambda d: d["zero"].__setitem__(0, d["zero"][0] + 1e-3), create=True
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

    longest, p99, n, takes, _out = _measure(lock, lambda: run(s, live))
    _report(name, longest, p99, n, takes)


# ---- crank ----------------------------------------------------------------------------------------------------------------------------------


class _Machine(Machine):
    """The stub G474 with the ORIGIN relabel the re-zero writes (rezero: m.origin(k, origin=...)); the relabel moves nothing."""

    def __init__(self, state="on"):
        super().__init__(state=state)
        self.origins: list[dict] = []
        self.clock = None  # (set with the engine's clock, in _crank)

    def origin(self, k_of, origin=None):
        self.origins.append(dict(k_of))

    def status(self):
        assert self.clock is not None, "_crank sets the engine's clock before the first status"
        self.clock.sleep(0.01)  # the G474's clock moves with each status it sends (rezero.read_after judges a reading by it)
        st = super().status()
        st.now = self.clock.now()
        return st


def _crank(tmp_path, monkeypatch, machine_state: str):
    real = calibio.store_write

    def slow(*a, **k):
        time.sleep(CRANK_STALL_S)
        return real(*a, **k)

    monkeypatch.setattr(calibio, "store_write", slow)
    c = calibio.load(Path(os.environ["SP2_CALIBRATION"]))
    m = _Machine(state=machine_state)
    e = engine(tmp_path, m, c)
    m.clock = e.clock
    e.stop_epoch, e.stop_pending, e.check_stop = None, None, None  # (the Stop hooks Engine.__init__ wires to the admission: none here)
    e.s.calib_path = os.environ["SP2_CALIBRATION"]  # (the session's own calibration file: realsession sets it at open)
    e.s.clock = e.clock  # (the session's clock: the one the engine's writes stamp with)
    e.s.keeper = None  # (the session's keeper: the host's standing hold of the machine; none in this stub)
    return e


def _crank_trim_setup(e) -> None:
    calwrites.trim(e, 0, 2.0)  # a trim leaves a ramp for the Stop to settle


def _skip_truth(e) -> list[float]:
    """A skip's truth: the engine's theta with leg 0 moved 0.2 degrees, as calrun.zero.apply's `skip` carries it."""
    th = [float(x) for x in e.th_now()]
    th[0] += 0.2
    return th


def _crank_skip(e):
    return calwrites.zero_apply(e, [0], _skip_truth(e), e.s.calib.rev, False, source="skip", origin={"source": "skip"})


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
    "crank_skip": ("stopped", None, _crank_skip),  # (the skip is judged at rest: zero_apply refuses an Enabled machine)
    "rigfold_fold": ("on", None, _crank_fold),
}


# (#254 fixed: the Stop's settle is staged under R and its store write runs after R is released; #255: the whole-turn fold's relabel runs on
# its worker outside R, and the fold's R part is its Stop, O(1))


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("name", sorted(CRANK))
def test_crank_writer_holds_r_for_its_o1_part(tmp_path, monkeypatch, name):
    state, setup, run = CRANK[name]
    e = _crank(tmp_path, monkeypatch, state)
    if setup is not None:
        setup(e)

    def lock(new):
        if new is None:
            return e.lock
        e.lock = e.s.runner.lock = new
        return new

    rev0 = e.s.calib.rev
    longest, p99, n, takes, out = _measure(lock, lambda: run(e))
    _report(name, longest, p99, n, takes)
    if name == "crank_settle":
        assert out is True, f"the settle found no trim ramp under way: {out!r}"
    if name == "rigfold_fold":
        assert out > rev0, f"the fold wrote nothing: rev {rev0} -> {out}"


# ---- the Stop verbs (#267): the power Stop and the script Stop, through their real handlers (host/session/powerverb.py, scriptverb.py) ----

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
    e = _crank(tmp_path, monkeypatch, "on")
    e.settle = trimsettle.settle_trim  # (the hub's injection, realbuild)
    calwrites.trim(e, 0, 2.0)  # a trim ramp under way, half way: the command has moved off the reading the trim started from
    with e.lock:
        e.tick(e.clock.now(), e.m.status())  # the ramp's first tick starts its clock
        ramp = e.ramp_deg
        assert ramp is not None, "the trim ramp is under way"
        ramp["t0"] -= ramp["T"] / 2
        e.tick(e.clock.now(), e.m.status())
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    monkeypatch.setattr(powerview, "crank", lambda eng, now: powerview.View("on", (), False, 0))  # (the power rules' view: a machine on, none failed)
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

    longest, p99, n, takes, _out = _measure(lock, run)
    _report(f"{verb}_stop_{stall}_stall", longest, p99, n, takes)
    assert e.ramp_deg is None, "the Stop left the trim ramp running"
    if verb == "power":
        assert e.c_deg is None, "the power Stop did not stop the machine"


# ---- the tick's own abnormal Stop (#269): a leg reads past its limit, the tick stops the machine under R ----------------------------------


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("stall", ["reply", "log"])
def test_tick_abnormal_stop_holds_r_for_its_o1_part(tmp_path, monkeypatch, stall):
    """The tick's breach (a leg 20 deg off its command, past HOLD_ERR) stops the machine: its state is O(1) under R, and the G474 stop and the
    event-log lines run on the engine's stop worker after R is released. The tick still sends its held command meanwhile (never a setpoint)."""
    e = _crank(tmp_path, monkeypatch, "on")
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

    longest, p99, n, takes, _out = _measure(lock, run)
    _report(f"tick_abnormal_stop_{stall}_stall", longest, p99, n, takes)
    assert "stop" in e.m.calls, "the G474 stop never went out"
    assert e.task.startswith("stopped:"), e.task


# ---- the whole-turn fold's Stop (#270): the tick's fold stops the machine under R, its I/O runs after R, and the relabel waits for that I/O ----


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize("stall", ["reply", "log"])
def test_fold_stop_holds_r_for_its_o1_part(tmp_path, monkeypatch, stall):
    """The fold's Stop (its state O(1) under R; the G474 stop and the log lines on the stop worker, #270), then the relabel: it must see the
    machine stopped, so it runs after the stop's I/O, never before it."""
    e = _crank(tmp_path, monkeypatch, "on")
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

    longest, p99, n, takes, rev = _measure(lock, run)
    _report(f"rigfold_fold_stop_{stall}_stall", longest, p99, n, takes)
    assert relabel_saw_stop == [True], f"the relabel ran before the Stop's I/O went out: {relabel_saw_stop}"
    assert rev > rev0, f"the fold wrote nothing: rev {rev0} -> {rev}"


# ---- the board record's end (#274): at pose 0 the legs are released, away from it they are stopped (host/calrun/boardrec.py Record.run) ----


@pytest.mark.usefixtures("cal_file")
@pytest.mark.parametrize(("case", "stall"), [("release", "reply"), ("release", "log"), ("stop", "reply"), ("stop", "log")])
def test_board_record_end_holds_r_for_its_o1_part(tmp_path, monkeypatch, case, stall):
    """The record's end under its loop lock: a release at pose 0 (its state O(1) under R; the G474 release and the run's end line after R, #274),
    or a stop away from pose 0 (#270). The release's run end is written only while a run is live, so the release case has one (a stub run)."""
    e = _crank(tmp_path, monkeypatch, "on")
    del e.log  # (the stub's no-op: the real Engine.log writes the event log, which is what stalls)
    if case == "release":
        e.run = SimpleNamespace(end=lambda *a, **k: True, prog=0, file=None, tape_error=None)  # a live run: its end line is written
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

    longest, p99, n, takes, ended = _measure(lock, run)
    _report(f"board_record_{case}_{stall}_stall", longest, p99, n, takes)
    assert ended == ("done" if case == "release" else "away"), ended
    assert action in e.m.calls, f"the G474 {action} never went out"
    if case == "release":
        assert e.c_deg is None and e.ramp_deg is None, "the release left a command"
    else:
        assert e.task.startswith("stopped:"), e.task
