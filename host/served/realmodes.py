"""The real machine's mode request, checked before anything moves (`{type: mode, mode, secs, scale?, record?, base?}`).

Pure: `plan` joins the request's own limits (secs, record name, base: balance only, host/served/realmodes.py `parse`) with the readiness
gate (host/session/modegate.py `require`: the stage and scale the mode runs at, or every missing item). It changes nothing. Starting
the mode (the way home, the drive, the trial's recording) is host/served/reallive.py's and host/served/realcmd.py's, which call `plan` first and
refuse with its ValueError; that wiring waits for p1-7 on main (the hot files)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from core import paths

from control import balltests
from control.balancer import trial_overrides
from host.base.policyhooks import Policed, Targets, Throws
from host.base import balljudge
from host.base.refused import is_number
from host.cal import zerogate
from host.session import leasing
from host.session import modegate
from host.session.policy import CERTIFY_S
from ..safety.ladder import TOP, Evidence, Ladder, scale_ok, status
from host.contract.modereg import MODES, TRIAL_MODES
from ..safety.trialmeter import TRIAL_MAX_S, Meter, Trial, judge
from host.session import automodes, modectx
from host.session.ballplay import Play
from host.session.modes import Balance
from . import realrecord, realsessionrec, seenball
from .realtarget import check_reach
from ..safety import certify
from .realscripts import CertifyTimeout, ask


@dataclass(frozen=True)
class Request:
    mode: str
    secs: float
    scale: float
    record: str | None
    base: str  # "home" (the only base offered yet)
    at: tuple[float, float] | None = (
        None  # balance only: where the trial rests the ball (mm, plate), from its first tick (None: the centre)
    )
    ctl: str = ""  # balance only: this trial's settings of the law, 'k=v,…' (control/balancer.py trial_overrides); "": the deploy's
    test: balltests.Program | None = None  # balance only: the ball test this trial plays (`secs` is then its program's)


@dataclass(frozen=True)
class Plan:
    request: Request
    stage: str | None  # None: a mode with no stage (idle, move, script)
    scale: float | None


def at_of(at: object, mode: str) -> tuple[float, float] | None:
    """A request's `at`: two finite numbers (mm, plate frame), and only on balance; its reach is checked at the start (the plate is the plant's)."""
    if at is None:
        return None
    if mode != "balance":
        raise ValueError(f"mode {mode}: at is balance's: it is where the ball rests")
    pair = list(at) if isinstance(at, (list, tuple)) else []
    if len(pair) != 2 or not all(map(is_number, pair)):
        raise ValueError(f"mode {mode}: at {at!r}: want [x, y], two numbers (mm, plate frame)")
    return float(pair[0]), float(pair[1])


def ctl_of(ctl: object, mode: str) -> str:
    """A request's `ctl`: the law's settings for this trial, only on balance, each one a tunable field (ValueError: not)."""
    if not isinstance(ctl, str):
        raise ValueError(f"mode {mode}: ctl {ctl!r}: want 'k=v,…'")
    if ctl and mode != "balance":
        raise ValueError(f"mode {mode}: ctl is balance's: the settings of its law")
    trial_overrides(ctl)
    return ctl


def test_of(msg: dict, mode: str) -> balltests.Program | None:
    """A request's `test` and `seed` as the program they name, only on balance and with nothing that says otherwise where the ball goes or for how long."""
    if msg.get("test") is None:
        if msg.get("seed") is not None:
            raise ValueError(f"mode {mode}: seed is a ball test's: name the test")
        return None
    if mode != "balance":
        raise ValueError(f"mode {mode}: test is balance's: a ball test")
    if both := [k for k in ("secs", "at") if msg.get(k) is not None]:
        raise ValueError(
            f"mode {mode}: test {msg['test']} says itself how long it is and where the ball goes: no {', '.join(both)}"
        )
    return balltests.program(msg["test"], msg.get("seed", 0))


def parse(msg: dict) -> Request:
    """A mode request's fields, checked (what its stage allows is the gate's to say: host/session/modegate.py require)."""
    mode = msg.get("mode")
    if mode not in MODES:
        raise ValueError(f"mode {mode!r}: one of {tuple(MODES)}")
    test = test_of(msg, mode)
    secs = msg.get("secs") if test is None else test.secs
    if not is_number(secs) or not 0 < secs <= TRIAL_MAX_S:
        raise ValueError(f"mode {mode}: secs {secs!r}: want a number in (0, {TRIAL_MAX_S:g}] (a trial is bounded)")
    scale = scale_ok(msg.get("scale", TOP), TOP, f"mode {mode}")
    record = msg.get("record")
    if record is not None and not (isinstance(record, str) and paths.RECORD_NAME.fullmatch(record)):
        raise ValueError(f"mode {mode}: record {record!r}: a name of letters, digits, '_', '.', '-' (1 to 64)")
    base = msg.get("base", "home")
    if base != "home" and mode != "balance":
        raise ValueError(f"mode {mode}: base is balance's: {mode} is about the sheet's origin")
    if base != "home":
        raise ValueError(
            f"mode {mode}: base {base!r}: only 'home' is offered (the plan's bases are not on the real machine yet)"
        )
    return Request(
        mode,
        float(secs),
        float(scale),
        record,
        base,
        at_of(msg.get("at"), mode),
        ctl_of(msg.get("ctl", ""), mode),
        test,
    )


def plan(snap: modegate.Snapshot, msg: dict) -> Plan:
    """The start of `msg`'s mode on the machine `snap` describes: refused (ValueError) with every missing item, or the stage and
    scale it runs at. The request's own limits are checked against the ladder's allowance for that stage."""
    mode = msg.get("mode")
    if mode not in MODES:
        raise ValueError(f"mode {mode!r}: one of {tuple(MODES)}")
    stage, scale = modegate.require(snap, mode, {"scale": msg["scale"]} if "scale" in msg else {})
    req = parse(msg)
    if scale is not None:  # (none named: the stage's allowance, not parse's)
        req = replace(req, scale=scale)
    return Plan(req, stage, scale)


def finish(tr, meter, ended: str, sig: str, machine: str, store, overrun: float) -> Evidence | None:
    """A finished trial's evidence (host/safety/trialmeter.py judge), kept in the ladder only when it ended done (a stopped or lost trial is no
    evidence). Returns the Evidence (kept or not) or None when there is nothing to judge."""

    if tr is None or meter is None:
        return None
    ev = judge(tr, meter.summary(ended, overrun), machine=machine, sig=sig, run=tr.record)
    if ended == "done" and store is not None:
        Ladder(store, machine).add(ev)
    return ev


def start(live, page, msg: dict) -> None:
    """{type: mode, mode: balance, secs, scale?, record?}, or a ball test ({…, test, seed}): the real machine's trial. Refused (ValueError, nothing
    changed) unless the readiness gate and the request's limits pass; then the session's Balance at the rung's tilt cap, the trial's clock and meter,
    and the recording, if asked for. A trial whose time is up puts the ball down, goes level and then holds (realhold.watch); its evidence is kept when
    it ended done (a test's is its own verdict, not the ladder's)."""
    snap = modegate.snapshot(live)
    p = plan(snap, msg)
    if p.request.mode not in TRIAL_MODES:
        raise ValueError(
            f"mode {p.request.mode}: the real trials run {' and '.join(TRIAL_MODES)} for now (its stage's trial is not built yet)"
        )
    if p.request.at is not None:  # (before the recording's name is taken)
        check_reach(live.session.ready()[0], *p.request.at, f"mode {p.request.mode}: at")

    rec = (
        realrecord.ServedRecording(
            p.request.record,
            f"trial {p.request.mode}",
            {
                "mode": p.request.mode,
                "stage": p.stage,
                "scale": p.scale,
                "machine": str(live.spec),
                **({"ctl": p.request.ctl} if p.request.ctl else {}),
                **leasing.owner_meta(live, page),
            },
            video_s=min(
                p.request.secs + balltests.START_S + 30.0, 600.0
            ),  # a trial is filmed: a test's start, the trial and a margin (camd ends a video at 600 s at most)
        )
        if p.request.record is not None
        else None
    )  # (a bad or taken name is refused here, before the machine moves)
    s = live.session
    if s.runner.sensor_fault is not None:
        raise ValueError(
            f"camera: {s.runner.sensor_fault}: Balance is not run without its camera (open the session again)"
        )
    s.require_on(settle=True)
    if (why := zerogate.drive_gate(live)) is not None:
        raise ValueError(f"mode {p.request.mode}: {why}")
    assert p.scale is not None  # (a ball mode has a stage, so a rung: plan)
    ctx = modectx.from_real(live, p.scale, trial_overrides(p.request.ctl))  # (refused: ValueError, nothing started)
    hold = (
        s.runner.sensor.hold() if s.runner.sensor is not None else None
    )  # the camera opens now, while the way home is certified (#550: it is closed at rest)
    try:
        _start(live, page, p, rec, snap, ctx, hold)
    except BaseException:
        if (
            hold is not None and live.trials.camera is not hold
        ):  # (a trial that took the hold is running: its end releases it)
            hold.release()
        raise


def _start(live, page, p, rec, snap, ctx, hold) -> None:
    """`start`'s body after the checks, with the camera's `hold` (None: no camera) opening: the way home certified, the camera waited for, the
    trial installed with the hold (host/served/realhold.py releases it when the trial ends)."""
    s = live.session
    level_why = (
        modectx.level_why()
    )  # (every read of the calibration file is before the install: after it nothing may fail, #867)
    epoch = live.admitted_epoch()  # (a Stop after this command was admitted voids this trial: checked again under the lock, before anything is installed)
    # the way home is certified (seconds) in the certify worker, said in the frames as `certifying` (kind balance) and cancelled by a Stop;
    # the Watch exists before the worker is made, so a Stop from here on is seen
    try:  # (the Watch stays the frames' `certifying` and a Stop's cancel target until the install below is done: realscripts.stop; made
        # inside the try, so a failure before the install (the ready gate) never leaves it as the session's planning)
        watch = certify.Watch({"kind": "balance", "name": p.request.mode, "mode": "balance"})
        live.planning = watch
        rig = s.ready()[
            0
        ].rig  # the twin's rig (the one the way home is planned on, as the session's own way_home plans it)
        with s.runner.lock:
            since = s.host.setpoint.copy()  # (where the way home starts: looked at again at the install)
        try:
            walks = watch.worker = certify.planner(s.ready()[0].signature)
            way = s.way_home(lambda start, _home, r: ask(walks, "plan_home", start, ctx.base, r, rig, watch=watch))
        except CertifyTimeout as e:  # (the certify worker said nothing for CERTIFY_S: refused, nothing installed)
            raise ValueError(
                f"mode {p.request.mode}: its way home was not certified: the certify worker said nothing for {CERTIFY_S:g} s (stuck): not run"
            ) from e
        mode = automodes.build(ctx, p.request.mode, way)
        law = automodes.limits(mode)  # (what the law was bound to: kept with the trial and in the log)
        if rec is not None:
            rec.meta["law"] = law
        known = seenball.load(snap.kind)
        if isinstance(mode, Balance):
            mode.size.recall(known)
        if hold is not None:
            if (why := s.runner.sensor.wait_ready()) is not None:
                raise ValueError(
                    f"mode {p.request.mode}: camera: {why}: the trial is not run (its camera did not open)"
                )
            _see_light(p.request.mode, s.runner.sensor.newest)
        # one section: the check, the install and the trial's bookkeeping (no Stop lands between them); the automatic recording, if on, gives
        # its tap to the trial's and is saved once the lock is let go (host/served/realsessionrec.py handover)
        with realsessionrec.handover(live, s) as given, s.runner.lock:
            live.stops.check(
                epoch
            )  # (a Stop during the build holds the machine: the way home must not be installed over that Hold)
            s.require_on()  # (again, under the lock: the tick that takes an Enable in cannot run now, and would drop this install if it had not)
            if (why := zerogate.drive_gate(live, installing=True)) is not None:
                raise ValueError(f"not run: {why}")
            if not np.allclose(
                s.host.setpoint, since
            ):  # (a Balance still running or going level: the way home would start with a jump)
                raise ValueError(f"mode {p.request.mode}: not run: the machine moved while it was certified")
            if p.request.at is not None:
                if not isinstance(mode, Policed) or not isinstance(mode.policy, Targets):
                    raise ValueError(f"mode {p.request.mode}: at: this mode has no target")
                mode.policy.set_target(p.request.at)  # (the trial's score reads the target in effect at each frame)
            automodes.rebase(
                mode, s.runner.next
            )  # the way home starts at the next tick after it is installed (building took seconds)
            s.host.mode = mode
            try:
                realsessionrec.yield_auto(live, rec, given)
                live.start_trial(page, p, rec, snap.sig, epoch)
                live.trials.camera = (
                    hold  # (under the lock the trial was registered in: a hold that ends it takes the camera's with it)
                )
            except (
                Exception
            ):  # the Balance is installed: it never drives without its trial (its watchdog only holds a started one)
                live.hold()
                raise
        s.log.add(
            "mode",
            mode=p.request.mode,
            stage=p.stage,
            scale=p.scale,
            level=ctx.level[3:5].tolist(),
            level_why=level_why,
            ctl=p.request.ctl,
            seen_mm=known,
            law=law,
            **({} if p.request.test is None else {"test": p.request.test.test, "seed": p.request.test.seed}),
        )
        if p.request.at is not None:  # (as realtarget.target logs it: bench/ballrun.py reads the returns from these)
            s.log.add("target", x=p.request.at[0], y=p.request.at[1])
    finally:
        live.planning = None


# the picture's mean below which a trial is refused: a dark room with the lamp off read 6/255 and no frame saw the ball (REAL ab2348-ball, #995);
# lit trials read about 108, and a lit room with the lamp off about 95.
DARK_LUM = 30.0


def _see_light(mode: str, newest) -> None:
    """A trial in the dark would only end "no ball": refused with how to light it (no one's lamp is changed: some balls are seen with it off, #1016)."""
    lum = None if newest is None else (newest.det or {}).get("lum")
    if lum is not None and lum < DARK_LUM:
        raise ValueError(
            f"mode {mode}: the camera's picture is dark (mean {lum:.0f}/255): light the room or `light set 0.15`, then start again"
        )


def store_path(kind: str) -> Path:
    """The ladder's file for this machine: the real machine's, or the emulator's (which never opens a real stage, host/safety/ladder.py)."""
    return paths.state_dir() / ("ladder.json" if kind == "real" else "ladder.emu.json")


def ladder_status(live) -> dict:
    """ladder.status: the evidence this machine has, under the calibration's signature now."""

    snap = modegate.snapshot(live)
    return (
        status(snap.ladder, snap.sig)
        if snap.ladder is not None
        else {"sig": snap.sig, "machine": snap.kind, "stages": {}}
    )


FINISH_JOIN_S = 1.0  # s: the shutdown waits this long, all together, for trial finishes still running (a finish: ~260 ms measured, the Ladder's fsync)


def start_finisher(live, fn) -> None:
    """(reallive.hold) a trial's finish on a thread of its own, tracked in `live.trials.finishers` under `finish_lock`: the list is rebuilt
    (finished threads dropped) and the thread started under that one lock. Once the shutdown has closed the list (close_finishers), the finish
    runs on the caller's thread instead: no thread starts after the join (round 9 nit 7)."""
    tr = live.trials
    with tr.finish_lock:
        if not tr.finish_closed:
            t = threading.Thread(target=fn, name="trial-finish", daemon=True)
            nxt = [x for x in tr.finishers if x.is_alive()] + [t]
            t.start()
            tr.finishers = nxt
            return
    fn()


def close_finishers(live) -> list:
    """(the shutdown) closes the finish list and returns the threads it holds: they are joined (join_finishers), and no finish is started
    after this (start_finisher runs it on its caller's thread)."""
    tr = live.trials
    with tr.finish_lock:
        tr.finish_closed = True
        return list(tr.finishers)


def join_finishers(threads) -> None:
    """The trial-finish threads still running at the shutdown get FINISH_JOIN_S together, so their evidence is written before the port is let
    go (round 7 review: a finish is not a daemon's to lose)."""
    end = time.monotonic() + FINISH_JOIN_S
    for t in list(threads):
        t.join(max(0.0, end - time.monotonic()))


def finish_trial(
    live,
    tr,
    mt,
    ended: str,
    sig: str,
    kind: str,
    overrun: float,
    seen_mm: float | None = None,
    test: dict | None = None,
) -> None:
    """(reallive.hold's finish thread) A finished trial's evidence (realmodes.finish: the judge and the ladder's write) and its message: on the
    trial-finish thread (hold), never under the runner's lock. `seen_mm`: the other ball the trial saw, for the next one. `test`: what the meter kept of
    a ball test (host/safety/trialmeter.py `tested`); its verdict is the trial's, and the ladder of the tilt gets no evidence from it."""
    if seen_mm is not None:
        try:
            seenball.keep(kind, seen_mm)
        except OSError as e:
            live._out({"type": "error", "message": f"the ball size seen was not saved ({type(e).__name__}: {e})"})
    if test is not None:
        _test_told(live, tr, ended, test)
        return
    try:
        ev = finish(
            tr, mt, ended, sig, kind, None if tr.ctl else store_path(kind), overrun
        )  # (another law than the deploy's: not kept)
    except Exception as e:  # noqa: BLE001 an evidence that is not saved (a full disk) is said to the page, never lost in silence (round 7)
        ev = None
        live._out(
            {
                "type": "error",
                "message": f"trial {tr.record or tr.mode}: its evidence was not saved ({type(e).__name__}: {e})",
            }
        )
    checks = [] if ev is None else ev.checks
    score = None if mt is None else mt.ball()["score"]
    out = {
        "type": "trial",
        "stage": tr.stage,
        "mode": tr.mode,
        "ended": ended,
        "ok": bool(ev and ev.ok),
        "run": tr.record,
        "checks": checks,
    }
    live._out({**out, **({"ctl": tr.ctl} if tr.ctl else {}), "score": score})


def _test_told(live, tr, ended: str, test: dict) -> None:
    """A ball test's `trial` message: the verdict without each step's row (the recording keeps them)."""
    verdict = dict(test["verdict"])
    if "steps" in verdict:
        verdict["steps"] = {k: v for k, v in verdict["steps"].items() if k != "each"}
    checks = verdict.pop("checks")
    out = {
        "type": "trial",
        "stage": tr.stage,
        "mode": tr.mode,
        "ended": ended,
        "ok": verdict["ok"],
        "run": tr.record,
        "checks": checks,
    }
    said = {"test": {**verdict, "start_s": test["start_s"], "said": balljudge.said(verdict)}}
    live._out({**out, **({"ctl": tr.ctl} if tr.ctl else {}), **said})


def refuse_second_tap(live, rec) -> None:
    """A script's or a trial's own recording while a session recording taps the host: refused (the tap is one; the session's tape holds the run).
    The automatic one is no refusal: it gives the tap to `rec` as `rec` attaches (realsessionrec.yield_auto, #1004)."""
    if rec is not None and live.recs.session_rec is not None and not realsessionrec.auto(live.recs.session_rec):
        raise ValueError(
            f"record {rec.name}: the session recording {live.recs.session_rec.name} is on (its tape holds this run too): stop it first"
        )


def _player(live, mode: Balance, tr: Trial, meter: Meter) -> Play:
    """The player of the trial's test in the running Balance: its orders are logged as `target`'s are (bench/ballrun.py reads both), a push also in the
    meter, and the trial's clock and meter begin where the program does (in the tick, so under the runner's lock)."""
    test = tr.test
    assert test is not None
    if not isinstance(mode.policy, Targets) or (test.pushes and not isinstance(mode.policy, Throws)):
        raise ValueError(
            f"mode {tr.mode}: test: this mode has no {'push' if isinstance(mode.policy, Targets) else 'target'}"
        )
    log = live.session.log

    def start(t: float) -> None:
        live.trials.trial = begun = tr.begin(t)
        live.trials.meter = fresh = Meter(begun, meter.home, meter.cap_deg)
        mode.on_sight = fresh.see
        log.add("ball_test", test=test.test, seed=test.seed, start_s=begun.start_s)

    def pushed(t: float, v: tuple[float, float]) -> None:
        live.trials.meter.push(t, v)
        log.add("push", vx=v[0], vy=v[1])

    return Play(test, mode.policy, start, lambda x, y: log.add("target", x=x, y=y), pushed)


def install_trial(live, page, p, rec, sig: str, epoch: int | None = None) -> None:
    """A real trial the page `page` started (`start` above, after the session's Balance is installed): its clock from now,
    its meter, and its recording (`rec`, made by the caller so a bad name is refused before anything moves), tapped from the same tick.
    `epoch` (the Stop count taken before the build): a Stop since starts none of it (check_stop)."""
    s = live.session
    req = p.request
    with s.runner.lock:
        live.stops.check(epoch)
        refuse_second_tap(live, rec)
        h = s.host
        secs = req.secs if req.test is None else balltests.START_S
        tr = Trial(req.mode, p.stage, p.scale, h.t, secs, req.record, req.ctl, req.test)
        plant = s.ready()[0]
        meter = Meter(tr, plant.home, automodes.limits(h.mode).get("cone_deg"))
        if isinstance(h.mode, Balance):
            h.mode.on_sight = meter.see
            if req.test is not None:
                h.mode.play = _player(live, h.mode, tr, meter)
        if rec is not None:
            rec.attach(h, s.machine, s.runner, log=s.log, camera=realrecord.camera_of(live), ball=s.ball)
        live.trials.trial, live.trials.meter = tr, meter
        live.trials.sig, live.trials.mark, live.started_by = sig, s.runner.mark(), page
        live.started_hold = s.machine.motion_hold()  # (as at any install: realhold.broken, SC3 #1199)
        live.recs.recording = rec
