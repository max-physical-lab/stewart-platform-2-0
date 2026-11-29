"""The crank-level rig's `legs.*` verbs (docs/unify-plan/12 §3, type `legs`) on the Engine, run on the loop's lock between ticks.

    run(eng, action, args) -> str   the outcome in words; Refused (a ValueError) when the verb is not allowed now
    power(eng, action, leg)         the power verbs on this rig: the engine's own enable / release / stop, and the machine's reboot

The platform's release guard (host/realsession.py Session.power) is the platform's: a crank-level rig has no platform pose to judge
a release by, so a release is the machine's (the G474 refuses it over unknown legs by itself; that refusal is raised to the page)."""

from __future__ import annotations

from . import recover
from .crankmap import MOVE_PEAK_MAX, TH_MAX, TH_MIN, Refused
from .engine import Engine

PEAK = 7.0  # deg/s: the default speed of a `move`


def legs_of(v) -> list[int]:
    """'all', one leg, a list, or a comma string of legs (0-5)."""
    if v == "all" or v == ["all"]:
        return list(range(6))
    if isinstance(v, int):
        out = [v]
    elif isinstance(v, str):
        out = [int(x) for x in v.replace(" ", "").split(",") if x != ""]
    else:
        out = [int(x) for x in v]
    if not out or any(not 0 <= i < 6 for i in out):
        raise Refused(f"legs {v!r}: 0-5 (or all)")
    return out


def run(eng: Engine, action: str | None, args: dict) -> str:
    if action == "start":
        return eng.start_run(args)
    if action in ("pause", "resume"):
        if not eng.run or eng.run.phase not in ("running", "pausing", "paused"):
            raise Refused("no run under way")
        eng.run.want = action == "resume"
        return action
    if action == "move":
        try:
            th, peak = float(args["theta"]), float(args.get("peak", PEAK))
        except (KeyError, TypeError, ValueError) as e:
            raise Refused(f"move: theta (deg) and peak (deg/s) are numbers ({e!r})") from e
        legs = legs_of(args.get("legs", "all"))
        if not (TH_MIN <= th <= TH_MAX) or not 0 < peak <= MOVE_PEAK_MAX:
            raise Refused(f"move: theta {TH_MIN:g}..{TH_MAX:g}, peak 0 < p <= {MOVE_PEAK_MAX:g} deg/s")
        eng.start_ramp(legs, th, peak)
        return f"move {legs} -> {th:g}"
    if action == "recover":
        recover.begin(eng)
        return "recovering"
    raise Refused(f"no legs action {action!r}")


def power(eng: Engine, action: str, leg: int | None = None) -> None:
    """A power verb on the crank-level rig (realcmd routes here; the platform's Session.power is not used on this rig)."""
    if action == "enable":
        if eng.m.status().state not in ("off", "stopped"):
            raise Refused(f"the machine is {eng.m.status().state}")
        eng.begin_enable()
    elif action == "release":
        eng.do_release()
    elif action == "stop":
        eng.do_stop("operator (page)")
    elif action == "reboot":
        if leg is None or not 0 <= leg < 6:
            raise Refused("power reboot needs a leg 0-5")
        eng.m.power("reboot", leg)
    elif action == "clear":
        eng.m.power("clear")
    else:
        raise Refused(f"no power action {action!r} on the crank-level rig")
