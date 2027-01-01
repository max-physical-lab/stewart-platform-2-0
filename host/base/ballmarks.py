"""What each mode of the ball tests (control/balltests.py) measures of a run, from the camera's sightings, and its pass marks:

    G  every point reached within `arrive_s` and kept to the next order.
    H  after every push the ball within BACK_MM of CENTRE inside BACK_S, and there until the next order. A push that was not made BACK_S before that, that
       was let go of with the ball not at CENTRE, does not ask what the level is to ask: the run is void. So is one with a push that gave the ball less
       speed than the level's and was made good, or more and was not (`_unlike`), as the camera measured it from there on. The other way round it says of
       the level's what it says of itself: made good at more, or not even at less.
    F  the ball's distance from where the path has it be at each moment, over the whole program, no more than `off_mm`; how long the ball comes after the
       path is told and not judged. A push off the path is judged as one of H is, from the path instead of CENTRE.

The words are those of robot testing: ISO 9283's pose stabilisation time, overshoot and path accuracy (`settle_s` counts from the order, not from the
first entry as ISO's does, so that it holds the way there too; `reach_s` is the first entry); of push recovery, the speed given, the farthest out, the
time back.
host/base/balljudge.py asks the rail and the camera first."""

from __future__ import annotations

import math
from typing import Any, NamedTuple

import numpy as np

from control.balltests import BACK_MM, BACK_S, CENTRE, Program, round_speed
from control.reference import Path

from . import ballscore

PUSH_MIN, PUSH_MAX = 0.75, 1.5  # of the speed asked: less is an easier push than the level's, more a harder one
PUSH_OWN = 50.0  # mm/s more than asked are the level's at any speed: so much an uneven ball at 50 mm/s gains by itself as it rolls (SIM, tennis ball)
PRECISE_MM = (5.0, 10.0)  # mm rms off the path that `precision` reads the speed at
SPEED_S = 0.12  # s of sightings a push's speed is read over (15 frames: their 0.5 mm of noise is 4 mm/s of it)


class Asked(NamedTuple):
    """What the program asked and got: a mark an order or a number ({ok, mark, why, at_s, …}, a number with its `value` and `limit`; none: the level judges
    only the rail), the verdict's own fields of the mode, and why the program did not ask what the level is to (None: it did)."""

    marks: list[dict[str, Any]]
    more: dict[str, Any]
    void: str | None = None


def read(p: Program, t: np.ndarray, xy: np.ndarray, pushed: np.ndarray) -> Asked:
    """The marks of the run whose ball was seen at `t` (s from the program's start), `xy` (mm), `pushed`: [(t, vx, vy)] of each push made, t when the ball
    was let go of."""
    if p.pushes:
        return _pushes(p, t, xy, pushed)
    if p.path is not None:
        return _followed(p, p.path, t, xy)
    return _goals(p, t, xy) if p.targets else Asked([], {})


def _goals(p: Program, t: np.ndarray, xy: np.ndarray) -> Asked:
    """G: host/base/ballscore.py step_score of the points the program told."""
    score = ballscore.step_score(t, xy, list(p.targets), p.arrive_mm)
    if p.arrive_s is None:
        return Asked([], {"steps": score})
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
    return Asked(marks, {"steps": score})


def _pushes(p: Program, t: np.ndarray, xy: np.ndarray, pushed: np.ndarray) -> Asked:
    """H: one mark a push the program asked."""
    marks, void = [], None
    for n, (when, vx, vy) in enumerate(p.pushes, 1):
        until = min((m[0] for m in p.targets if m[0] > when), default=p.secs)
        made = [q for q in pushed if when - 0.01 <= q[0] <= until - BACK_S]
        if not made:
            void = void or f"push {n} was not made: the ball did not rest where it starts, or got to its speed too late"
            continue
        at = float(made[0][0])
        marks.append(_push(t, xy - CENTRE, at, np.array([vx, vy]), until, at + SPEED_S))
        void = void or _unlike(n, marks[-1])
    return Asked(marks, _given(marks), void)


def _unlike(n: int, one: dict[str, Any]) -> str | None:
    """Why push `n` does not say how the level's would have ended (None: it does)."""
    given, asked = one["mm_s"], one["asked_mm_s"]
    if given is None:
        return f"push {n} was let go of with the ball not where it was to go through"
    if given >= PUSH_MIN * asked if one["ok"] else given <= max(PUSH_MAX * asked, asked + PUSH_OWN):
        return None
    return f"push {n} gave the ball {given} mm/s of the {asked:g} asked: too {'slow' if given < asked else 'fast'}"


def _given(marks: list[dict[str, Any]]) -> dict[str, Any]:
    keep = ("at_s", "asked_mm_s", "mm_s", "out_mm", "back_s")
    return {"pushes": [{k: m[k] for k in keep} for m in marks]}


def _push(
    t: np.ndarray, off: np.ndarray, at: float, v: np.ndarray, until: float, by: float = math.inf
) -> dict[str, Any]:
    """The push made at `at` to send the ball through where it is to stay (`off`: mm from there) at `v`, and what the ball did until the next order: `mm_s`
    the most speed it had that way from when it went through (a speed: over the SPEED_S about its moment); from there on `out_mm` the farthest off and
    `back_s` when it was back for good. None of them: it did not go through, not by `by`."""
    asked = math.hypot(*v)
    way = off @ (v / asked)
    past = (t >= at) & (t < until) & (way >= 0)
    out: dict[str, Any] = {
        "ok": False,
        "mark": f"back within {BACK_MM:g} mm from {BACK_S:g} s on",
        "why": "away",
        "at_s": round(at, 2),
        "asked_mm_s": round(asked),
        "mm_s": None,
        "out_mm": None,
        "back_s": None,
    }
    if not past.any() or t[past.argmax()] > by:
        return out
    through = float(t[past.argmax()])
    given = [
        float(np.polyfit(t[w], way[w], 1)[0])
        for s in t[(t >= through - SPEED_S / 2) & (t <= through + SPEED_S)]
        if (w := (t >= s) & (t <= s + SPEED_S)).sum() > 2
    ]
    after = (t >= through) & (t < until)
    r = np.hypot(*off[after].T)
    back = ballscore.settle_at(t[after] - through, r, BACK_MM)
    return {
        **out,
        "ok": back is not None and back <= BACK_S,
        "mm_s": round(max(given)) if given else None,
        "out_mm": round(float(r.max()), 1),
        "back_s": back,
    }


def _followed(p: Program, path: Path, t: np.ndarray, xy: np.ndarray) -> Asked:
    """F: the root mean square and the largest distance off the path (host/base/ballscore.py path_score), and a mark a push."""
    score = ballscore.path_score(t, xy, path)
    marks: list[dict[str, Any]] = []
    for name, key, limit in zip(("rms", "largest"), ("rms_mm", "max_mm"), p.off_mm, strict=True):
        value = score[key]
        ok = value is not None and value <= limit
        mark = f"{name} distance off the path (mm)"
        marks.append({"ok": ok, "mark": mark, "why": "off", "value": value, "limit": f"<= {limit:g}", **score})
    if not path.kicks:
        return Asked(marks, {"path": score})
    off, ends = xy - path.at(t, kicked=False)[0], [k.at - k.over for k in path.kicks[1:]] + [p.secs]
    pushes = [
        _push(t, off, k.at - k.over / 4, np.array([k.vx, k.vy]), until)
        for k, until in zip(path.kicks, ends, strict=True)
    ]
    void = next((why for n, one in enumerate(pushes, 1) if (why := _unlike(n, one))), None)
    return Asked([*pushes, *marks], {"path": score, **_given(pushes)}, void)


def precision(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """F in one figure, from the verdicts of its runs: how fast (`mm_s`) the ball goes round before its rms distance off the path passes each of PRECISE_MM
    (`under_mm`), read between the levels that are a circle and nothing more, at each the median run's; `at_least`: the fastest of them kept under it too.
    Without such a level nothing."""
    rms: dict[float, list[float]] = {}
    for v in verdicts:
        speed = round_speed(v["test"])
        if speed is not None and v["void"] is None and v["path"]["rms_mm"] is not None:
            # a ball at the rail was off the path for good, whatever it had kept to until then
            rms.setdefault(speed, []).append(math.inf if v["rail"]["contacts"] else v["path"]["rms_mm"])
    rounds = sorted((speed, float(np.median(of))) for speed, of in rms.items())
    if not rounds:
        return []
    out = []
    for mm in PRECISE_MM:
        over = next((n for n, (_, r) in enumerate(rounds) if r > mm), None)
        if over is None:
            out.append({"under_mm": mm, "mm_s": round(rounds[-1][0]), "at_least": True})
            continue
        (v0, r0), (v1, r1) = rounds[over - 1] if over else (0.0, 0.0), rounds[over]
        out.append({"under_mm": mm, "mm_s": round(v0 + (v1 - v0) * (mm - r0) / (r1 - r0)), "at_least": False})
    return out


def precision_said(of: list[dict[str, Any]]) -> str:
    """`precision` in words."""
    said = [f"under {x['under_mm']:g} mm up to {'at least ' if x['at_least'] else ''}{x['mm_s']} mm/s" for x in of]
    return "rms off the path " + ", ".join(said)


def stretch(p: Program, f: dict[str, Any]) -> tuple[float, float]:
    """(from, to) s of the program that the failure `f` is about. A point not kept: from that order to the next one; a ball not back from a push: from
    its let-go to the next order. At the rail, and farthest off a path: the BACK_S up to it, in which a law that works puts a ball right again."""
    at = f["at_s"]
    if f["why"] in ("rail", "off"):
        return at - BACK_S, at
    orders = [m[0] for m in p.targets] if p.path is None else [k.at - k.over for k in p.path.kicks]
    return at, min((t for t in orders if t > at), default=p.secs)


def last_order(p: Program, at: float) -> dict[str, Any]:
    """What the program had asked last by `at` s, and how long before (`told_s`); empty: nothing yet."""
    path = p.path
    kicks = [] if path is None else [(k.at, k.vx, k.vy) for k in path.kicks]
    if path is not None and path.changes:
        due = [(c.at - c.over / 2, {"change": n}) for n, c in enumerate(path.changes, 1)]
    elif p.pushes or kicks:
        due = [
            (t, {"push": n, "asked_mm_s": round(math.hypot(x, y))}) for n, (t, x, y) in enumerate(p.pushes or kicks, 1)
        ]
    else:
        points = [CENTRE, *((x, y) for _, x, y in p.targets)]
        due = [
            (m[0], {"point": n, "step_mm": round(math.dist(points[n], points[n - 1]), 1)})
            for n, m in enumerate(p.targets, 1)
        ]
    due = [(t, what) for t, what in due if t <= at]
    return {"told_s": round(at - due[-1][0], 2), **due[-1][1]} if due else {}


def ordered(f: dict[str, Any]) -> str:
    """`last_order` in words."""
    if "push" in f:
        return f"{f['told_s']:g} s after push {f['push']}, of {f['asked_mm_s']} mm/s"
    if "change" in f:
        return f"{f['told_s']:g} s after change {f['change']} of its path began"
    return f"{f['told_s']:g} s after point {f['point']} was told, {f['step_mm']:g} mm from the one before"


def said(f: dict[str, Any]) -> str:
    """A mark that was missed, in words."""
    if f["why"] == "off":
        return off(f)
    if f["why"] == "shakes":
        return f"the plate shook: it was asked to tilt {f['value']:g} deg/s to and fro for nothing, {f['share']:.2f} of the way it had to go"
    if f["why"] == "late":
        kept = "never reached"
        if f["reach_s"] is not None:
            kept = f"reached after {f['reach_s']:g} s, {f['out_mm']:g} mm off after that"
        return f"the point told at {f['at_s']:g} s was {kept}"
    back = "was not back" if f["back_s"] is None else f"was back after {f['back_s']:g} s"
    return f"pushed at {f['at_s']:g} s, to {f['mm_s']} mm/s, the ball went {f['out_mm']:g} mm out and {back}"


def off(s: dict[str, Any]) -> str:
    """A path_score in words."""
    lag = "no lag fits" if (ms := s["lag_ms"]) is None else f"{abs(ms)} ms {'behind' if ms >= 0 else 'ahead'}"
    return f"{s['rms_mm']:g} mm rms off the path, at most {s['max_mm']:g} mm at {s['at_s']:g} s, {lag}"
