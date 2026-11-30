"""The real machine's mode request, checked before anything moves (08 §P5.5, `{type: mode, mode, secs, scale?, record?, base?}`).

Pure: `plan` joins the request's own limits (secs, record name, base: balance only, host/served/realmodes.py `parse`) with the readiness
gate (host/safety/modegate.py `require`: the stage, tier and scale the mode runs at, or every missing item). It changes nothing. Starting
the mode (the way home, the drive, the trial's recording) is host/served/realdrive.py's and host/served/realcmd.py's, which call `plan` first and
refuse with its ValueError; that wiring waits for p1-7 on main (the hot files)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from core import paths

from ..safety import modegate
from ..safety.ladder import FIRST_SCALE, Evidence, max_scale
from ..modereg import MODES
from .realrecord import NAME
from ..safety.trialmeter import TRIAL_MAX_S


@dataclass(frozen=True)
class Request:
    mode: str
    secs: float
    scale: float
    record: str | None
    base: str  # "home" (the only base offered yet)


@dataclass(frozen=True)
class Plan:
    request: Request
    stage: str | None  # None: a mode with no stage (idle, move, script)
    tier: str | None
    scale: float | None


def parse(msg: dict, *, done: float = 0.0) -> Request:
    """A mode request's fields, checked: `done` is the largest scale this session's runs have passed (host/safety/ladder.py max_scale)."""
    mode = msg.get("mode")
    if mode not in MODES:
        raise ValueError(f"mode {mode!r}: one of {tuple(MODES)}")
    secs = msg.get("secs")
    if not isinstance(secs, (int, float)) or isinstance(secs, bool) or not (math.isfinite(secs) and 0 < secs <= TRIAL_MAX_S):
        raise ValueError(f"mode {mode}: secs {secs!r}: want a number in (0, {TRIAL_MAX_S:g}] (a trial is bounded)")
    scale = msg.get("scale", FIRST_SCALE)
    allowed = max_scale(done)
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or not (0 < scale <= allowed + 1e-12):
        raise ValueError(f"mode {mode}: scale {scale!r}: the ladder allows at most {allowed:.3g} now (done {done:g})")
    record = msg.get("record")
    if record is not None and not (isinstance(record, str) and NAME.fullmatch(record)):
        raise ValueError(f"mode {mode}: record {record!r}: a name of letters, digits, '_', '.', '-' (1 to 64)")
    base = msg.get("base", "home")
    if base != "home" and mode != "balance":
        raise ValueError(f"mode {mode}: base is balance's: {mode} is about the sheet's origin")
    if base != "home":
        raise ValueError(f"mode {mode}: base {base!r}: only 'home' is offered (the plan's bases are not on the real machine yet)")
    return Request(mode, float(secs), float(scale), record, base)


def plan(snap: modegate.Snapshot, msg: dict) -> Plan:
    """The start of `msg`'s mode on the machine `snap` describes: refused (ValueError) with every missing item, or the stage, tier and
    scale it runs at. The request's own limits are checked against the ladder's allowance for that stage."""
    mode = msg.get("mode")
    if mode not in MODES:
        raise ValueError(f"mode {mode!r}: one of {tuple(MODES)}")
    stage, tier, _ = modegate.require(snap, mode, {"scale": msg["scale"]} if "scale" in msg else {})
    done = snap.ladder.done(stage, snap.sig) if stage is not None and snap.ladder is not None else 0.0
    req = parse(msg, done=done)
    return Plan(req, stage, tier, req.scale if stage is not None else None)


TRIAL_MODES = ("balance",)  # the real trials: balance (S1, S2). catch, return and rally wait for their stages (P5.7; P5.5b's d-stage)
MM = 1e-3


def plate_radius_mm(plant) -> float:
    """The plate's half-width (mm) from the plant's geometry: the estimate must stay this far from the centre (S2's 20 mm margin)."""
    return float(plant.m.geom("plate").size[0]) / MM


def finish(tr, meter, ended: str, sig: str, machine: str, store, overrun: float) -> Evidence | None:
    """A finished trial's evidence (host/safety/trialmeter.py judge), kept in the ladder only when it ended done (a stopped or lost trial is no
    evidence). Returns the Evidence (kept or not) or None when there is nothing to judge."""
    from ..safety.ladder import Ladder
    from ..safety.trialmeter import judge

    if tr is None or meter is None:
        return None
    ev = judge(tr, meter.summary(ended, overrun), machine=machine, sig=sig, run=tr.record)
    if ended == "done" and store is not None:
        Ladder(store, machine).add(ev)
    return ev


def start(live, page, msg: dict) -> None:
    """{type: mode, mode: balance, secs, scale?, record?}: the real machine's trial. Refused (ValueError, nothing changed) unless the
    readiness gate and the request's limits pass; then the session's Balance at the rung's tilt cap, the trial's clock and meter, and the
    recording, if asked for. The trial ends in a Hold (realdrive: the watchdog's `over`), and its evidence is kept when it ended done."""
    snap = modegate.snapshot(live)
    p = plan(snap, msg)
    if p.request.mode not in TRIAL_MODES:
        raise ValueError(f"mode {p.request.mode}: the real trials run {' and '.join(TRIAL_MODES)} for now (its stage's trial comes with P5.7)")
    from .. import automodes, modectx
    from . import realrecord

    rec = realrecord.Recording(p.request.record, f"trial {p.request.mode}", {"mode": p.request.mode, "stage": p.stage, "scale": p.scale}) \
        if p.request.record is not None else None  # (a bad or taken name is refused here, before the machine moves)
    s = live.session
    if s.runner.sensor_fault is not None:
        raise ValueError(f"camera: {s.runner.sensor_fault}: Balance is not run without its camera (open the session again)")
    s.require_on()
    assert p.scale is not None  # (a ball mode has a stage, so a rung: plan)
    ctx = modectx.from_real(live, p.scale)  # (refused: ValueError, nothing started)
    mode = automodes.build(ctx, p.request.mode, s.way_home())  # the way home is certified (seconds): built before the tick's lock is taken
    with s.runner.lock:
        automodes.rebase(mode, s.runner.next)  # the way home starts at the next tick after it is installed (building took seconds)
        s.host.mode = mode
        s.mode = p.request.mode
    s.log.add("mode", mode=p.request.mode, stage=p.stage, scale=p.scale)
    live.start_trial(page, p, rec, snap.sig)


def store_path(kind: str) -> Path:
    """The ladder's file for this machine: the real machine's, or the emulator's (which never opens a real stage, host/safety/ladder.py)."""
    return paths.state_dir() / ("ladder.json" if kind == "real" else "ladder.emu.json")


def ladder_status(live) -> dict:
    """ladder.status (08 §P5.5): the evidence this machine has, under the calibration's signature now."""
    from ..safety.ladder import status

    snap = modegate.snapshot(live)
    return status(snap.ladder, snap.sig) if snap.ladder is not None else {"sig": snap.sig, "machine": snap.kind, "stages": {}}
