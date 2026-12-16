"""The kinematic side of the motion space: what
needs no meshes.
  IK closes on the tracked branch (space/tracked_platform.py, no branch jump)
  every joint inside its swept range, and every partner range (space/limits.py)
With the operational error (space/error.py) every pose of its ball must pass.
A stop (the violation that ends a move) is {type, …}:
  reach | branch  {legs, within?}   the closed-form IK has no solution / flips
                                    (within: somewhere in the error ball)
  joint           {leg, joint, qDeg, limitDeg, slackDeg, a, b, partner?}
  collision | clearance {kind, a, b, need?} (the meshes; need: the margin plus
                                    the error's share)
  singular        {moved}           (a step under the tolerance moves a part
                                    more than its step)
                  {legs, within, joint} (a joint's swing over the error ball
                                    does not shrink order by order: space/error.py)
  condition       {sigma, cond, need, within} (with the error: the rod lines'
                                    σ_min under the margin plus its fall
                                    over the ball, space/condition.py)
"""

from __future__ import annotations

from . import condition
from .error import slack
from .jsjson import fixed, number


def kinematic(P, pose, limits, partners: bool = True, err=None) -> dict:
    """Solve `pose` on P's tracked branch -> {r, stop, dq, ball}. stop None:
    every kinematic constraint holds and P is at pose (dq, ball: the error's
    slack, with err); else P is where it was."""
    saved, r = P.save(), P.solve(pose)
    if not r.ok:
        legs = [i for i, ok in enumerate(r.legs_ok) if not ok]
        return {"r": r, "stop": {"type": "branch" if r.jump.any() else "reach", "legs": legs}}
    s = slack(P, err) if err else {"dq": None}
    j = None
    if "stop" not in s and limits is not None:
        j = limits.first(r.q, partners=partners, slack=s["dq"])
    c = condition.first(P, r, err) if "stop" not in s and not j and err else None  # the machine's margin
    if "stop" not in s and not j and not c:
        return {
            "r": r,
            "stop": None,
            "dq": s["dq"],
            "ball": s.get("ball"),
            "ratio": s.get("ratio"),
            "rigid": s.get("rigid"),
        }
    P.restore(saved)
    return {"r": r, "stop": s.get("stop") or c or {**(j or {}), "type": "joint"}}


def _part(name: str) -> str:
    """'legs/leg_1/rod/end_plate_a' -> 'L1 rod/end_plate_a'"""
    if name.startswith("legs/leg_"):
        leg, _, rest = name[len("legs/leg_") :].partition("/")
        return f"L{leg} {rest}"
    return name


def stop_text(s) -> str:
    """One line naming what a stop is."""
    if not s:
        return "free"
    within = f" within the {number(s['within'])} mm error" if s.get("within") else ""
    legs = ", ".join(map(str, s.get("legs", [])))
    if s["type"] == "reach":
        return f"out of reach{within} (leg {legs})"
    if s["type"] == "branch":
        return f"IK branch flips{within} (leg {legs})"
    if s["type"] == "singular" and "joint" in s:
        return f"near a singularity{within} ({s['joint']} swings faster each order)"
    if s["type"] == "singular":
        return f"near a singularity (parts move {fixed(s['moved'], 1)} mm in a step under the tolerance)"
    if s["type"] == "condition":
        return f"ill-conditioned{within}: the rod lines' σ_min {fixed(s['sigma'], 3)} < {fixed(s['need'], 3)}"
    if s["type"] == "joint":
        what = "clearance" if s.get("partner") else "limit"
        less = f" − {fixed(s['slackDeg'], 1)}° error" if s["slackDeg"] > 0 else ""
        return f"L{s['leg']} {s['joint']} {what} {fixed(s['limitDeg'], 1)}°{less} ({_part(s['a'])} × {_part(s['b'])})"
    if s["type"] == "bound":  # the fast wall (space/probe.py): its lower bounds cannot certify the pair
        return f"no clearance bound {_part(s['a'])} × {_part(s['b'])} (needs ≥ {fixed(s['need'], 1)} mm over the error)"
    need = f" (needs {fixed(s['need'], 1)} mm with the error)" if s.get("need") else ""
    return f"{s['type']} {_part(s['a'])} × {_part(s['b'])}{need}"
