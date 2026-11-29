"""The real machine's mode request, checked before anything moves (08 §P5.5, `{type: mode, mode, secs, scale?, record?, base?}`).

Pure: `plan` joins the request's own limits (secs, record name, base: balance only, host/realmodes.py `parse`) with the readiness
gate (host/modegate.py `require`: the stage, tier and scale the mode runs at, or every missing item). It changes nothing. Starting
the mode (the way home, the drive, the trial's recording) is host/realdrive.py's and host/realcmd.py's, which call `plan` first and
refuse with its ValueError; that wiring waits for p1-7 on main (the hot files)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import modegate
from .ladder import FIRST_SCALE, max_scale
from .modereg import MODES
from .realrecord import NAME
from .trialmeter import TRIAL_MAX_S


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
    """A mode request's fields, checked: `done` is the largest scale this session's runs have passed (host/ladder.py max_scale)."""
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
