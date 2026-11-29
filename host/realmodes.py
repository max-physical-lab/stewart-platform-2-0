"""The real machine's mode request, checked before anything moves (08 §P5.5, `{type: mode, mode, secs, scale?, record?, base?}`).

This module is the request's shape and its limits, pure: a trial's length, its scale against the ladder's allowance, its
record name, and `base` (balance only: Return and Rally are about the sheet's origin, host/returner.py). Starting the mode (the
readiness gate, the way home, the drive) is the session's, in host/realdrive.py: it calls `parse` first and refuses with its
ValueError, and changes nothing."""

from __future__ import annotations

import math
from dataclasses import dataclass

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
