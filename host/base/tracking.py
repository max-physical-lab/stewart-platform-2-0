"""The one score of a motion: what the plate was told against what it did (a `move`, a `stream`, a script's run; the CLI's `result.score`, and
`meta.tracking` of a recording, written once at its export by host/served/tape_export.py). Poses are [x y z roll pitch yaw], mm and deg.

Fields, one name and one unit each, present only when measured (a motion with fewer than two samples is `{"measured": false, "why"}`):
  secs        length of the window, s: from the command to the last sample, which is after the motion has ended (the plate had arrived at reach_s/settle_s)
  samples     how many samples the numbers rest on (the CLI's are the hub's frames, ~30 a second: its resolution; a recording's are 200 a second)
  track_mm    {max, rms} of the plate's distance from the setpoint the host was commanding each tick, translation
  track_deg   the same for rotation (the largest of roll, pitch, yaw)
  and, with a `target` (the pose the motion was to end at):
  final_mm, final_deg   where the last sample stands from the target
  reach_s     s from the command until the plate was first within the tolerance of the target (null: it never was)
  settle_s    s from the command until it was within it and stayed (null: it had not settled by the last sample)
  planned_s   a move's own planned time T, s (what late_s is against; only a move has one)
  tol         {mm, deg}: the tolerance reach_s and settle_s are judged by (MOVE_TOL_MM, MOVE_TOL_DEG)
  late_s      settle_s less `planned_s` (a move's own T): how much slower than planned (null without a plan or a settle)

A Balance trial's score is the ball's, not the plate's (`ball_score`, from the camera's sightings; fields: `BALL_HELP`)."""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import ArrayLike

MOVE_TOL_MM, MOVE_TOL_DEG = 1.0, 0.5  # a motion that ends farther than this from its target is `short`; the machine's tracking is far inside it
BALL_GAP_S = 0.1  # s: a ball no camera frame has had for longer than this is unseen there


def residual(pose, goal) -> tuple[float, float]:
    """(mm, deg) between two poses: the translation's norm, the rotation's largest axis."""
    d = np.asarray(pose, float) - np.asarray(goal, float)
    return float(np.linalg.norm(d[:3])), float(np.abs(d[3:]).max())


def arrived(mm, deg):
    """Whether a distance (mm, deg: a number or an array of them) is inside the tolerance: the one rule that says `done`, `reach_s` and `settle_s`."""
    return (mm <= MOVE_TOL_MM) & (deg <= MOVE_TOL_DEG)


def _stat(x: np.ndarray) -> dict:
    return {"max": round(float(x.max()), 3), "rms": round(float(np.sqrt((x**2).mean())), 3)}


def _arrival(ts: np.ndarray, p: np.ndarray, target, lo: float, planned_s: float | None) -> dict:
    """The score's fields about the target: where the last sample stands, when the plate first came within the tolerance, when it did and stayed."""
    g = np.asarray(target, float)
    mm, deg = np.linalg.norm(p[:, :3] - g[:3], axis=1), np.abs(p[:, 3:] - g[3:]).max(axis=1)
    inside = arrived(mm, deg)
    outside = np.flatnonzero(~inside)
    first = int(inside.argmax()) if inside.any() else None
    settled = int(outside[-1]) + 1 if len(outside) and inside[-1] else (0 if inside[-1] else None)  # (None: the last sample is out of it)
    settle = None if settled is None else round(float(ts[settled] - lo), 3)
    return {
        "tol": {"mm": MOVE_TOL_MM, "deg": MOVE_TOL_DEG},
        **({} if planned_s is None else {"planned_s": round(float(planned_s), 3)}),
        "final_mm": round(float(mm[-1]), 3),
        "final_deg": round(float(deg[-1]), 3),
        "reach_s": None if first is None else round(float(ts[first] - lo), 3),
        "settle_s": settle,
        "late_s": None if settle is None or planned_s is None else round(settle - float(planned_s), 3),
    }


def score(
    t,
    pose,
    setpoint,
    target=None,
    t_cmd: float | None = None,
    planned_s: float | None = None,
    start: float | None = None,
    end: float | None = None,
) -> dict:
    """The score of the samples (t s, pose, setpoint) taken from `t_cmd` (the first sample when None), or only those with t in [start, end] (a script's
    stretch of its recording): see the module's fields. `target`: the pose the motion was to end at (none: a script has no one end)."""
    t = np.asarray(t, float)
    lo = (t[0] if len(t) else 0.0) if t_cmd is None else t_cmd
    keep = t >= lo if start is None or end is None else (t >= start) & (t <= end)
    if keep.sum() < 2:
        return {"measured": False, "why": "fewer than two samples of the plate's pose and setpoint came while it moved"}
    ts, p, s = t[keep], np.asarray(pose, float)[keep], np.asarray(setpoint, float)[keep]
    d = p - s
    out: dict = {
        "secs": round(float(ts[-1] - (lo if start is None else start)), 3),
        "samples": int(keep.sum()),
        "track_mm": _stat(np.linalg.norm(d[:, :3], axis=1)),
        "track_deg": _stat(np.abs(d[:, 3:]).max(axis=1)),
    }
    return out if target is None else {**out, **_arrival(ts, p, target, lo, planned_s)}


HELP = (
    "result.score (host/base/tracking.py): secs = the window from the command to the last sample; track_mm/track_deg = {max, rms} distance of the plate "
    "from the setpoint it was told each tick; final_mm/final_deg = from the target at the end; reach_s = s until first within tol; settle_s = s until within "
    "tol for good; planned_s = a move's planned T; late_s = settle_s - planned_s (null: never settled or no plan). A score with too few samples is "
    '{"measured": false, "why"}.'
)


def ball_score(off: ArrayLike, secs: float, tol_mm: float, start: float = 0.0) -> dict[str, Any]:
    """The score of a Balance trial's ball over [start, secs] s of the trial: `off` = [(t, dx, dy)], each camera frame that had the ball, its
    time from the trial's start and the ball's offset (mm) from where it was to rest. Only what the camera saw, never the estimate: a
    stretch with no sighting longer than BALL_GAP_S is unseen (`unseen_s`), breaks a hold and is not filled in. Fields: `BALL_HELP`."""
    a = np.asarray(off, float).reshape(-1, 3)
    a = a[(a[:, 0] >= start) & (a[:, 0] <= secs)]
    if len(a) < 2:
        return {"measured": False, "why": "the camera had the ball on fewer than two frames of the window"}
    t, r = a[:, 0], np.hypot(a[:, 1], a[:, 2])
    gaps = np.diff(np.concatenate([[start], t, [secs]]))  # (gaps[i]: before sample i; the last one: after the last sample)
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
    at_end = not cut[-1]  # (seen when the window ended)
    first = int(inside.argmax()) if inside.any() else None
    return {
        "secs": round(float(secs - start), 3),
        "samples": len(t),
        "track_mm": _stat(r),
        "tol": {"mm": tol_mm},
        "final_mm": round(float(r[-1]), 3) if at_end else None,
        "reach_s": None if first is None else round(float(t[first]) - start, 3),
        "settle_s": round(since - start, 3) if since is not None and at_end else None,
        "held_s": round(held, 3),
        "unseen_s": round(float(gaps[cut].sum()), 3),
    }


BALL_HELP = (
    "result.score of `mode balance --secs` (host/base/tracking.py ball_score): the ball as the camera saw it, its distance from where it was to "
    "rest: track_mm = {max, rms}; reach_s = s until first within tol.mm; settle_s = s until within it to the end; held_s = longest unbroken stretch "
    "seen within it; unseen_s = time with no sighting (not filled in); final_mm = where it ended (null, as settle_s: unseen then). Without "
    'sightings: {"measured": false, "why"}. The recording keeps the sightings (meta.ball.off), so the score can be computed again from it.'
)
