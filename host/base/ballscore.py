"""The ball's scores, from the camera's sightings only, never the estimate: a Balance trial (`ball_score`, fields: `BALL_HELP`), the rail
(`rail_score`), the points it was told (`step_score`) and a path (`path_score`). The plate's own score is host/base/tracking.py."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from control.reference import Path
from host.base.tracking import stat

# s: a ball no camera frame has had for longer than this is unseen there. A REAL frame reaches the host 2-4 ms after its exposure, 38 ms at
# the most (33k frames of 8 tapes, 12-13), so the frames a trial's end loses in the pipeline are far inside this and BALL_END_S (#667).
BALL_GAP_S = 0.1
BALL_END_S = 0.5  # s: a ball last seen no longer than this before the window's end is still where it was last seen (a dropout); longer, it is lost


def ball_score(
    off: ArrayLike, secs: float, tol_mm: float, start: float = 0.0, unread: ArrayLike = ()
) -> dict[str, Any]:
    """The score of a Balance trial's ball over [start, secs] s of the trial: `off` = [(t, dx, dy)], each camera frame that had the ball, its
    time from the trial's start and the ball's offset (mm) from where it was to rest. Only what the camera saw, never the estimate: a
    stretch with no sighting longer than BALL_GAP_S breaks a hold and is not filled in. `unread`: the times of the frames that saw a ball
    and whose sighting was not taken: of such a stretch, what they cover is `untracked_s`, the rest `unseen_s`. Fields: `BALL_HELP`."""
    a = np.asarray(off, float).reshape(-1, 3)
    a = a[(a[:, 0] >= start) & (a[:, 0] <= secs)]
    if len(a) < 2:
        return {"measured": False, "why": "the camera had the ball on fewer than two frames of the window"}
    t, r = a[:, 0], np.hypot(a[:, 1], a[:, 2])
    gaps = np.diff(
        np.concatenate([[start], t, [secs]])
    )  # (gaps[i]: before sample i; the last one: after the last sample)
    cut = gaps > BALL_GAP_S + 1e-9
    inside = r <= tol_mm
    held, since = 0.0, None  # since: where the unbroken stretch within tol that ends at sample i began
    for i in range(len(t)):
        if not inside[i]:
            since = None
            continue
        if since is None or cut[i]:
            since = float(t[i])
        held = max(held, float(t[i]) - since)
    u = np.asarray(unread, float)
    frames = np.diff(
        np.concatenate([[start], np.sort(np.r_[t, u[(u >= start) & (u <= secs)]]), [secs]])
    )  # (between any two that saw it)
    unseen = float(frames[frames > BALL_GAP_S + 1e-9].sum())
    last_seen = float(gaps[-1])  # (s from the last sighting to the window's end)
    at_end = last_seen <= BALL_END_S + 1e-9
    first = int(inside.argmax()) if inside.any() else None
    return {
        "secs": round(float(secs - start), 3),
        "samples": len(t),
        "ball_mm": stat(r, t - start),
        "tol": {"mm": tol_mm},
        "final_mm": round(float(r[-1]), 3) if at_end else None,
        "reach_s": None if first is None else round(float(t[first]) - start, 3),
        "settle_s": round(since - start, 3) if since is not None and at_end else None,
        "held_s": round(held, 3),
        "unseen_s": round(unseen, 3),
        "untracked_s": round(float(gaps[cut].sum()) - unseen, 3),
        "last_seen_s": round(last_seen, 3),
    }


def kept_ball(score: Any) -> Any:
    """A kept ball score as it reads now: before #1155 the ball's distance was `track_mm`, the name of the plate's tracking error."""
    if isinstance(score, dict) and "track_mm" in score:
        return {("ball_mm" if k == "track_mm" else k): v for k, v in score.items()}
    return score


STEP_TOL_MM = 10.0  # mm: a commanded point is reached inside half a golf ball's radius (proposed; the camera's noise at rest is under 1 mm)
STEP_MIN_MM = 15.0  # a target change nearer than this is no step (the law's own noise)
STEP_TAIL_S = 0.5  # s: where the ball stands at the end of a step (the median of its last samples)


RAIL_MM = 120.0  # mm from the plate's centre, 20 inside its edge: the ball is at the rail (a tennis ball rests 122–126 out against REAL's, 12-24)
RAIL_OFF_MM = 5.0  # inside RAIL_MM: the contact is over (the camera's noise is under 1 mm)


def rail_score(t: ArrayLike, xy: ArrayLike) -> dict[str, Any]:
    """How often the ball came to the plate's rail after it was first inside, for how long (s) and when first (`first_s`, on the clock of `t`; None: never):
    the plate is to lose its rail, so each of `contacts` is a dropped ball, whatever the run's other scores say. `t`, `xy`: the seen samples, mm on the plate; one alone out there is the detector's jump.
    A plate without a rail (the simulator's) is read by the same distance."""
    t, r = np.asarray(t, float), np.hypot(*np.asarray(xy, float).reshape(-1, 2).T)
    contacts, secs, first = 0, 0.0, None
    at = None  # whether the ball is at the rail (None: not yet inside)
    for i in range(len(t)):
        if r[i] < RAIL_MM - RAIL_OFF_MM:
            at = False
        elif at is False and r[i] >= RAIL_MM and r[i - 1] >= RAIL_MM:
            at, contacts = True, contacts + 1
            first = float(t[i - 1]) if first is None else first
        elif at:
            secs += float(t[i] - t[i - 1])
    return {"contacts": contacts, "secs": round(secs, 2), "first_s": None if first is None else round(first, 3)}


def rail_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' rail_score as one, and the `runs` with a contact."""
    return {
        "runs": sum(e["contacts"] > 0 for e in each),
        "contacts": sum(e["contacts"] for e in each),
        "secs": round(sum(e["secs"] for e in each), 2),
    }


def settle_at(ts: np.ndarray, r: np.ndarray, tol_mm: float) -> float | None:
    """When the distances `r` (at times `ts`) were within `tol_mm` from then to the last sample; None: the last sample is outside it."""
    inside = r <= tol_mm
    if not len(r) or not inside[-1]:
        return None
    out = np.flatnonzero(~inside)
    return round(float(ts[0 if not len(out) else int(out[-1]) + 1]), 3)


def _step(ts: np.ndarray, p: np.ndarray, goal: np.ndarray, tol_mm: float) -> dict[str, Any] | None:
    """One step's fields (step_score's), from the samples from the change on (`ts`: s since it; `p`: n+1 positions, the first the one the ball
    was at when told); None: the change is nearer than STEP_MIN_MM."""
    start, p = p[0], p[1:]
    way = goal - start
    d = float(np.hypot(*way))
    if d < STEP_MIN_MM:
        return None
    r = np.hypot(*(p - goal).T)
    inside = r <= tol_mm
    first = int(inside.argmax()) if inside.any() else None
    settle = settle_at(ts, r, tol_mm)
    return {
        "d_mm": round(d, 1),
        "reach_s": None if first is None else round(float(ts[first]), 3),
        "settle_s": settle,
        "overshoot_mm": round(float(max(0.0, ((p - goal) @ (way / d)).max())), 1),
        "exits": 0 if first is None else int((inside[first:-1] & ~inside[first + 1 :]).sum()),
        "final_mm": round(float(np.median(r[ts >= ts[-1] - STEP_TAIL_S])), 1),
    }


def step_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """The steps (step_score's `each`, one run's or several's) as one set: how many settled, the settle time's median, p90 and worst, the
    overshoot's and the final error's median and worst (null with no step), the exits."""
    done = [e["settle_s"] for e in each if e["settle_s"] is not None]

    def worst(key: str) -> dict[str, float] | None:
        v = [e[key] for e in each]
        return {"median": round(float(np.median(v)), 3), "max": float(max(v))} if v else None

    return {
        "settled": len(done),
        "settle_s": None
        if not done
        else {
            "median": round(float(np.median(done)), 3),
            "p90": round(float(np.percentile(done, 90)), 3),
            "max": max(done),
        },
        "overshoot_mm": worst("overshoot_mm"),
        "final_mm": worst("final_mm"),
        "exits": sum(e["exits"] for e in each),
    }


def step_score(
    t: ArrayLike, xy: ArrayLike, targets: list[tuple[float, float, float]], tol_mm: float = STEP_TOL_MM
) -> dict[str, Any]:
    """How the ball went to each point it was told to (`targets`: [(t, x, y)], mm on the plate, t on the clock of `t`): per step, from the
    first sample after the change to the next change (the end): `reach_s` first within tol, `settle_s` within it from then to the end of the
    step, `overshoot_mm` past the target along the step, `exits` times it left tol again after reaching it, `final_mm` the median distance over
    the last STEP_TAIL_S. `d_mm`: from where the ball was when told. Only sightings (`t`, `xy` of seen frames); a change under STEP_MIN_MM is
    no step. The totals are over every step: `settled` of `n`, the median and worst of each."""
    t, p = np.asarray(t, float), np.asarray(xy, float).reshape(-1, 2)
    marks = sorted(targets)
    each: list[dict[str, Any]] = []
    for k, (when, x, y) in enumerate(marks):
        a, b = (
            int(np.searchsorted(t, when)),
            int(np.searchsorted(t, marks[k + 1][0] if k + 1 < len(marks) else math.inf)),
        )
        if (
            b - a >= 2
            and (one := _step(t[a:b] - when, p[np.r_[max(a - 1, 0), a:b]], np.array([x, y], float), tol_mm)) is not None
        ):
            each.append({"t_s": round(float(when - t[0]), 2), **one})
    return {"tol_mm": tol_mm, "n": len(each), "each": each, **step_totals(each)}


LAG_S = 0.3  # s: the longest lag `path_score` looks for, under a quarter of the ball tests' shortest turn


def path_score(t: ArrayLike, xy: ArrayLike, path: Path) -> dict[str, Any]:
    """How the ball kept to a `path` begun at t = 0, from its sightings: `rms_mm` and `max_mm` (at `at_s`) from where it was to be at each, and `lag_ms`, the
    shift of time that brings the two closest (positive: the ball comes later; null: none within LAG_S, or fewer than two sightings)."""
    t, p = np.asarray(t, float), np.asarray(xy, float).reshape(-1, 2)
    if len(t) < 2:
        return {"rms_mm": None, "max_mm": None, "at_s": None, "lag_ms": None}
    off = np.hypot(*(p - path.at(t)[0]).T)
    lag: float = 0.0
    for _ in range(8):  # (Gauss-Newton: under 0.1 ms off after 4 at any lag within LAG_S)
        r, v, _ = path.at(t - lag)
        moved = float((v * v).sum())
        lag -= float(((p - r) * v).sum()) / moved if moved > 0 else math.inf
        if abs(lag) > LAG_S:
            break
    return {
        "rms_mm": round(float(np.sqrt(np.mean(off**2))), 1),
        "max_mm": round(float(off.max()), 1),
        "at_s": round(float(t[off.argmax()]), 2),
        "lag_ms": round(1e3 * lag) if abs(lag) <= LAG_S else None,
    }


def path_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' path_score as one: the median and the worst of each number (null: no run has it)."""

    def spread(key: str) -> dict[str, float] | None:
        v = [e[key] for e in each if e[key] is not None]
        return {"median": round(float(np.median(v)), 1), "max": max(v)} if v else None

    return {key: spread(key) for key in ("rms_mm", "max_mm", "lag_ms")}


BALL_SHORT = (  # (plain `mode --help`; 20 is ladder.BALL_MM, which tests/test_ball_score.py holds it to)
    "result.score of a ball trial (mm from the goal, whole trial): held_s = longest stretch within 20 mm, settle_s = s until within it for good, "
    "reach_s = s until first within it, ball_mm = {max, rms}, final_mm = at the last sighting. All fields: `--help --full`."
)
BALL_HELP = (
    "result.score of `mode balance --secs` (host/base/ballscore.py ball_score): the ball as the camera saw it, its distance from where it was to "
    "rest: ball_mm = {max, rms, at_s: when the worst was}; reach_s = s until first within tol.mm; settle_s = s until within it to the end; held_s = longest unbroken stretch "
    "seen within it; unseen_s = time no frame saw a ball (not filled in); untracked_s = further time frames saw one and the gate took none (in the air, sunk, far), which breaks a hold too; final_mm = where it stood at the trial's last sighting, last_seen_s before the end (null, as settle_s, when that is over BALL_END_S = 0.5 s: the ball was lost; the `state.ball` printed after the command is read later, once the plate is let go and the ball rolls on); tol.mm is the band reach_s, settle_s and held_s are judged in. Without "
    'sightings: {"measured": false, "why"}. The recording keeps the sightings (meta.ball.off; the times of the untaken frames in meta.ball.unread), so the score can be computed again from it. '
    "`runs list` repeats held_s, final_mm and reach_s of each recorded trial."
)
