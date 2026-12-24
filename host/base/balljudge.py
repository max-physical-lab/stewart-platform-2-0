"""The verdict on one run of a ball test (control/balltests.py): the one judge of the simulator, the hub and a tape read back.

It reads what the camera saw and nothing else, in this order:

1. The rail (host/base/tracking.py rail_score): one contact is a dropped ball, and the run has failed whatever else it did.
2. Void: neither passed nor failed. The camera had the ball for less than SEEN_MIN of the time (up to the contact, where there is one: a ball that
   ran off unseen is not a verdict on the law), the program did not run to its end, or the ball never came to rest at the start.
3. The mode's own marks. G: every point reached within `arrive_s` and kept to the next order.

The words are those of robot testing (ISO 9283 pose stabilisation time and overshoot; safe-control-gym: constraint violations before the error). `settle_s`
counts from the order, not from the first entry as ISO's does, so that it holds the way there too; `reach_s` is the first entry."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from control.balltests import CENTRE, SEEN_MIN, START_S, Program

from . import tracking

BEFORE_S = 0.5  # s before a contact in which the data is asked what went wrong (a ball crosses half the plate in it)
AT_CAP = 0.95  # of the law's tilt cap: the tilt has no room left


def judge(
    p: Program,
    seen: ArrayLike,
    secs: float,
    *,
    started: bool = True,
    ended: str = "done",
    plate: ArrayLike = (),
    cap_deg: float | None = None,
) -> dict[str, Any]:
    """`seen`: [(t, x, y)] of each camera frame that had the ball (s from the program's start, mm on the plate); `secs`: how long the program ran;
    `ended`: "done", or why it was cut short; `started`: the ball came to rest at the start (False: `seen` and `secs` are the start's own); `plate`:
    [(t, tilt asked, tilt off the asked)] deg; `cap_deg`: the law's tilt cap. `ok`: passed; `void`: why the run is no verdict (None: it is one);
    `fail`: the first failure."""
    s = np.asarray(seen, float).reshape(-1, 3)
    s = s[(s[:, 0] >= 0) & (s[:, 0] <= secs)]
    t, xy = s[:, 0], s[:, 1:]
    out: dict[str, Any] = {"test": p.test, "seed": p.seed, "ok": False, "void": None, "secs": round(secs, 2)}
    if not started:
        return {**out, **_not_started(xy, ended)}
    rail = tracking.rail_score(t, xy)
    until = secs if rail["first_s"] is None else rail["first_s"]
    share = _seen(t, until)
    marks, more = _goals(p, t, xy)
    out |= {
        "seen_pct": round(100 * share, 1),
        "out_mm": round(float(np.hypot(*xy.T).max()), 1) if len(xy) else None,
        "rail": rail,
        **more,
    }
    played = ended == "done" and secs >= p.secs - 0.05
    if share < SEEN_MIN:
        out["void"] = f"the camera had the ball {100 * share:.0f} % of the time (needs {100 * SEEN_MIN:g} %)"
    elif rail["first_s"] is not None:
        out["fail"] = _contact(p, t, xy, rail["first_s"], plate, cap_deg)
    elif not played:
        out["void"] = f"the run ended after {secs:.1f} of its {p.secs:g} s: {ended}"
    elif late := next((m for m in marks if not m["ok"]), None):
        out["fail"] = {k: v for k, v in late.items() if k != "ok"}
    out["ok"] = out["void"] is None and "fail" not in out
    out["checks"] = [
        _check("rail contacts", rail["contacts"], "0", not rail["contacts"]),
        _check("the ball seen (%)", out["seen_pct"], f">= {100 * SEEN_MIN:g}", share >= SEEN_MIN),
        _check("the program played (s)", out["secs"], f"{p.secs:g}", played),
        *_kept(marks),
    ]
    return out


def _not_started(xy: np.ndarray, ended: str) -> dict[str, Any]:
    """`void` and `checks` of a run whose ball did not come to rest at the start."""
    where = f"last seen {math.dist(xy[-1], CENTRE):.0f} mm out" if len(xy) else "never seen"
    void = f"the ball did not come to rest at the start within {START_S:g} s ({where})"
    if ended != "done":
        void = f"the run ended before its start: {ended}"
    return {"void": void, "checks": [_check("the ball at rest at the start", where, f"within {START_S:g} s", False)]}


def _check(name: str, value: object, limit: str, ok: bool) -> dict[str, Any]:
    return {"name": name, "value": value, "limit": limit, "ok": bool(ok)}


def _kept(marks: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """The check of the mode's own marks (none: the level judges only the rail)."""
    if marks:
        good = sum(m["ok"] for m in marks)
        yield _check(marks[0]["mark"], f"{good} of {len(marks)}", "all", good == len(marks))


def _seen(t: np.ndarray, until: float) -> float:
    """The share of [0, until] s in which a frame had the ball no longer than BALL_GAP_S ago."""
    if until <= 0:
        return 1.0 if len(t) else 0.0
    gaps = np.diff(np.concatenate([[0.0], t[t <= until], [until]]))
    return 1.0 - float(gaps[gaps > tracking.BALL_GAP_S + 1e-9].sum()) / until


def _goals(p: Program, t: np.ndarray, xy: np.ndarray) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(one mark a point, when the test asks for arrival; the fields of G): host/base/tracking.py step_score of the points the program told."""
    if not p.targets:
        return [], {}
    score = tracking.step_score(t, xy, list(p.targets), p.arrive_mm)
    if p.arrive_s is None:
        return [], {"steps": score}
    name = f"points kept within {p.arrive_mm:g} mm from {p.arrive_s:g} s on"
    first = float(t[0]) if len(t) else 0.0
    marks = []
    for when, x, y in p.targets:
        e = next((e for e in score["each"] if abs(e["t_s"] + first - when) < 0.02), None)
        ok = e is not None and e["settle_s"] is not None and e["settle_s"] <= p.arrive_s
        since = (t >= when + p.arrive_s) & (t < min([m[0] for m in p.targets if m[0] > when], default=math.inf))
        far = np.hypot(*(xy[since] - [x, y]).T)
        marks.append(
            {
                "ok": ok,
                "mark": name,
                "why": "late",
                "at_s": when,
                "out_mm": round(float(far.max()), 1) if len(far) else None,
                "reach_s": e and e["reach_s"],
                "settle_s": e and e["settle_s"],
            }
        )
    return marks, {"steps": score}


def _contact(
    p: Program, t: np.ndarray, xy: np.ndarray, at: float, plate: ArrayLike, cap_deg: float | None
) -> dict[str, Any]:
    """The first contact with the rail: when, how far out the ball went, how fast it came, what had been asked, and what the BEFORE_S before it say of the
    camera and the plate."""
    r = np.hypot(*xy.T)
    w = (t >= at - 0.1) & (t <= at)
    near = (t >= at - BEFORE_S) & (t <= at)
    out: dict[str, Any] = {
        "why": "rail",
        "at_s": round(at, 2),
        "out_mm": round(float(r[(t >= at) & (t <= at + BEFORE_S)].max()), 1),
        "speed_mm_s": round(float(np.polyfit(t[w], r[w], 1)[0])) if w.sum() > 2 else None,
        "unseen_s": round(float(np.diff(np.concatenate([[max(at - BEFORE_S, 0.0)], t[near]])).max()), 3),
    }
    if (n := sum(m[0] <= at for m in p.targets)) > 0:
        when, x, y = p.targets[n - 1]
        step = math.dist((x, y), p.targets[n - 2][1:] if n > 1 else CENTRE)
        out |= {"told_s": round(at - when, 2), "step_mm": round(step, 1), "point": n}
    q = np.asarray(plate, float).reshape(-1, 3)
    q = q[(q[:, 0] >= at - BEFORE_S) & (q[:, 0] <= at)]
    if len(q):
        out |= {
            "tilt_deg": round(float(q[:, 1].max()), 1),
            "behind_deg": round(float(q[:, 2].max()), 1),
            "cap_deg": cap_deg,
        }
    return out


def said(v: dict[str, Any]) -> str:
    """A verdict in one line: passed, void and why, or its first failure with what the data says of it."""
    head = f"{v['test']} seed {v['seed']}: "
    if v["void"] is not None:
        return f"{head}void, {v['void']}"
    if (f := v.get("fail")) is None:
        return f"{head}passed"
    if f["why"] == "late":
        kept = (
            "never reached"
            if f["reach_s"] is None
            else f"reached after {f['reach_s']:g} s, {f['out_mm']:g} mm off after that"
        )
        return f"{head}the point told at {f['at_s']:g} s was {kept} (asked: {f['mark']})"
    return f"{head}at the rail at {f['at_s']:g} s, {f['out_mm']:g} mm out" + "".join(_blame(f))


def _blame(f: dict[str, Any]) -> Iterator[str]:
    """What the data has on the parts in the BEFORE_S before a contact, in the order the ball's position passes them: the camera, the law's order, the plate."""
    if f["speed_mm_s"] is not None:
        yield f", at {f['speed_mm_s']} mm/s"
    if "told_s" in f:
        yield f"; {f['told_s']:g} s after point {f['point']} was told, {f['step_mm']:g} mm from the one before"
    if f["unseen_s"] > tracking.BALL_GAP_S:
        yield f"; the camera had lost the ball for {f['unseen_s']:g} s"
    if "tilt_deg" in f:
        cap = f["cap_deg"]
        full = cap is not None and f["tilt_deg"] >= AT_CAP * cap
        yield f"; the tilt asked was {f['tilt_deg']:g}°" + (
            "" if cap is None else f" of {cap:g}°" + (", its cap" if full else "")
        )
        yield f", the plate up to {f['behind_deg']:g}° behind"
