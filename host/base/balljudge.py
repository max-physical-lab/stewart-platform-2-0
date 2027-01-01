"""The verdict on one run of a ball test (control/balltests.py): the one judge of the simulator, the hub and a tape read back.

It reads what the camera saw and nothing else, in this order:

1. The rail (host/base/ballscore.py rail_score): one contact is a dropped ball, and the run has failed whatever else it did.
2. Void: neither passed nor failed. The camera had the ball for less than SEEN_MIN of the time (up to the contact, where there is one: a ball that
   ran off unseen is not a verdict on the law), the program did not run to its end or did not ask what the level is to ask (a push not made, or one
   whose speed was so far off that its end does not tell the level's: host/base/ballmarks.py), or the ball never came to rest at
   the start. A failure is void too when the camera gave too few frames in the stretch it is about (`_thin`): of several marks missed, in the stretch of each. A contact speaks for the run alone: without the rail
   the ball would be gone, and what follows is no test.
3. The mode's own marks (host/base/ballmarks.py), and that the plate did not tremble (`_steady`). A program played to its end that missed one has failed, whatever ended the run after it; one that
   kept them all is void when something did (a fault while the ball is put down): the machine is what has to be looked at."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from control.balltests import CENTRE, SEEN_MIN, START_S, Program

from . import ballmarks, ballscore
from .steady import SPARE_MAX, shake, travel

BEFORE_S = 0.5  # s before a contact in which the data is asked what went wrong (a ball crosses half the plate in it), and in which frames are counted
AT_CAP = 0.95  # of the law's tilt cap: the tilt has no room left


def judge(
    p: Program,
    seen: ArrayLike,
    secs: float,
    *,
    started: bool = True,
    ended: str = "done",
    pushed: ArrayLike = (),
    plate: ArrayLike = (),
    cap_deg: float | None = None,
    camera: tuple[ArrayLike, float] | None = None,
    tilt: ArrayLike = (),
) -> dict[str, Any]:
    """`seen`: [(t, x, y)] of each camera frame that had the ball (s from the program's start, mm on the plate); `secs`: how long the program ran;
    `ended`: "done", or why it was cut short; `started`: the ball came to rest at the start (False: `seen` and `secs` are the start's own); `pushed`:
    [(t, vx, vy)] of each push made; `plate`: [(t, tilt asked, tilt off the asked)] deg; `cap_deg`: the law's tilt cap; `camera`: when each frame was
    exposed, with the ball or without, and how many a second there should be (None: a simulated camera misses none); `tilt`: [(t, roll, pitch)] deg asked at each tick (none: how steady the plate was is not judged; `shake_deg_s`: how much of it looks like shaking, told and not judged). `ok`: passed; `void`: why the run is no
    verdict (None: it is one); `fail`: the first failure."""
    s = np.asarray(seen, float).reshape(-1, 3)
    s = s[(s[:, 0] >= 0) & (s[:, 0] <= secs)]
    t, xy = s[:, 0], s[:, 1:]
    out: dict[str, Any] = {"test": p.test, "seed": p.seed, "ok": False, "void": None, "secs": round(secs, 2)}
    if not started:
        return {**out, **_not_started(xy, ended)}
    rail = ballscore.rail_score(t, xy)
    until = secs if rail["first_s"] is None else rail["first_s"]
    share = _seen(t, until)
    asked = ballmarks.read(p, t, xy, np.asarray(pushed, float).reshape(-1, 3))
    out |= {
        "seen_pct": round(100 * share, 1),
        "out_mm": round(float(np.hypot(*xy.T).max()), 1) if len(xy) else None,
        "rail": rail,
        **asked.more,
    }
    q = np.asarray(tilt, float).reshape(-1, 3)
    q = q[(q[:, 0] >= 0) & (q[:, 0] <= secs)]
    out |= _shaken(q)
    marks = [*asked.marks, *_steady(q)]
    played = secs >= p.secs - 0.05
    if share < SEEN_MIN:
        out["void"] = f"the camera had the ball {100 * share:.0f} % of the time (needs {100 * SEEN_MIN:g} %)"
    elif rail["first_s"] is not None:
        out |= _failed(p, [_contact(p, t, xy, rail["first_s"], plate, cap_deg)], camera)
    elif not played:
        out["void"] = f"the run ended after {secs:.1f} of its {p.secs:g} s: {ended}"
    elif asked.void is not None:
        out["void"] = asked.void
    elif missed := [{k: v for k, v in m.items() if k != "ok"} for m in marks if not m["ok"]]:
        out |= _failed(p, missed, camera)
    elif ended not in ("done", "still rolling"):  # (how the ball is put down is no mark of the program)
        out["void"] = f"the program was played, then the run ended: {ended}"
    out["ok"] = out["void"] is None and "fail" not in out
    out["checks"] = [
        _check("rail contacts", rail["contacts"], "0", not rail["contacts"]),
        _check("the ball seen (%)", out["seen_pct"], f">= {100 * SEEN_MIN:g}", share >= SEEN_MIN),
        _check("the program played (s)", out["secs"], f"{p.secs:g}", played),
        *_kept(marks),
    ]
    return out


def _shaken(q: np.ndarray) -> dict[str, float]:
    shook = shake(q[:, 0], q[:, 1:])
    return {} if shook is None else {"shake_deg_s": round(shook, 2)}


def _steady(q: np.ndarray) -> Iterator[dict[str, Any]]:
    """The mark of a plate that does not tremble (host/base/steady.py), at any level: the ball may be where it should and the machine shake all the same."""
    if (way := travel(q[:, 0], q[:, 1:])) is not None:
        yield {
            "mark": "tilt travelled for nothing (deg/s)",
            "why": "shakes",
            "value": round(way.spare, 2),
            "limit": f"<= {SPARE_MAX:g}",
            "share": round(way.share, 3),
            "ok": way.spare <= SPARE_MAX,
        }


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
    """The checks of the mode's own marks (none: the level judges only the rail): one a name, its `value` against its `limit`, or how many were kept."""
    for name in dict.fromkeys(m["mark"] for m in marks):
        of = [m for m in marks if m["mark"] == name]
        good = sum(m["ok"] for m in of)
        yield _check(name, of[0].get("value", f"{good} of {len(of)}"), of[0].get("limit", "all"), good == len(of))


def _seen(t: np.ndarray, until: float) -> float:
    """The share of [0, until] s in which a frame had the ball no longer than BALL_GAP_S ago."""
    if until <= 0:
        return 1.0 if len(t) else 0.0
    gaps = np.diff(np.concatenate([[0.0], t[t <= until], [until]]))
    return 1.0 - float(gaps[gaps > ballscore.BALL_GAP_S + 1e-9].sum()) / until


def _failed(p: Program, fails: list[dict[str, Any]], camera: tuple[ArrayLike, float] | None) -> dict[str, Any]:
    """What its failures make of the run: it has failed on the first of `fails` in whose stretch the camera gave its frames (a plate
    that shakes was not read by the camera); without one it is void."""
    thin = [None if f["why"] == "shakes" else _thin(camera, *ballmarks.stretch(p, f)) for f in fails]
    return {"fail": fails[thin.index(None)]} if None in thin else {"void": thin[0]}


def _thin(camera: tuple[ArrayLike, float] | None, since: float, by: float) -> str | None:
    """Why it is the camera that has to be looked at (None: it is not): the BEFORE_S within [since, by] s that miss the most frames, where that is more than
    BALL_GAP_S of them: in one hole, or a few at a time."""
    if camera is None:
        return None
    t, fps, since = np.sort(np.asarray(camera[0], float)), camera[1], max(since, 0.0)
    ends = np.append(t[(t > since) & (t < by)], by)
    starts = np.maximum(ends - BEFORE_S, since)
    due = (ends - starts) * fps
    got = np.searchsorted(t, ends, side="right") - np.searchsorted(t, starts, side="right")
    k = int((due - got).argmax())
    if due[k] - got[k] <= ballscore.BALL_GAP_S * fps:
        return None
    return f"the camera gave {got[k]} of {due[k]:.0f} frames in the {ends[k] - starts[k]:.1f} s to {ends[k]:.1f} s"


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
    out |= ballmarks.last_order(p, at)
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
        return f"{head}passed" + (f" ({ballmarks.off(v['path'])})" if "path" in v else "")
    if f["why"] != "rail":
        return f"{head}{ballmarks.said(f)} (asked: {f['mark']}{' ' + f['limit'] if 'limit' in f else ''})"
    return f"{head}at the rail at {f['at_s']:g} s, {f['out_mm']:g} mm out" + "".join(_blame(f))


def _blame(f: dict[str, Any]) -> Iterator[str]:
    """What the data has on the parts in the BEFORE_S before a contact, in the order the ball's position passes them: the camera, the law's order, the plate."""
    if f["speed_mm_s"] is not None:
        yield f", at {f['speed_mm_s']} mm/s"
    if "told_s" in f:
        yield f"; {ballmarks.ordered(f)}"
    if f["unseen_s"] > ballscore.BALL_GAP_S:
        yield f"; the camera had lost the ball for {f['unseen_s']:g} s"
    if "tilt_deg" in f:
        cap = f["cap_deg"]
        full = cap is not None and f["tilt_deg"] >= AT_CAP * cap
        yield f"; the tilt asked was {f['tilt_deg']:g}°" + (
            "" if cap is None else f" of {cap:g}°" + (", its cap" if full else "")
        )
        yield f", the plate up to {f['behind_deg']:g}° behind"
