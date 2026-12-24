"""One trial's numbers, per commanded step: how the ball and the tilt did in each stretch between two target moves (the stretch, not the
trial, is the unit: a trial of six steps is six draws), plus the pushes it took and whether tracking was lost (no sighting in the last BALL_END_S of the trial, or one outside the plate: a ball does not leave the plate).

Per step: `final_mm` (median distance over the step's last STEP_TAIL_S), `hold_mm` (median distance while holding: from HOLD_FROM_S after the
move), and for a step of at least STEP_MIN_MM, `settle_s` (inf: never within the tolerance), `overshoot_mm`, `exits`, `reach_s`: those four come
from host/base/tracking.py step_score, the one step score (the ball tests and the tape report use it), so they are the same numbers. `slips` (the ball
starts to roll again after resting: speed from under SLIP_LO to over SLIP_HI mm/s, over ±SLIP_HALF s of sightings; the hunting of #985) and
`jitter_dps` (rms of the commanded tilt's rate) are of the hold, `peak_tilt_deg` and `near_cap_pct` (time within NEAR_CAP_DEG of the cap) of the
whole step, `far_mm` the farthest the ball went from the plate's centre, `dropout_gap_s` the longest time between two sightings. Every distance is from the target in force.
Per trial that begins on a new ball (`meta.swap`: the first trial after the ball changed): `swap` holds one row, `catch_s` (s from the trial's start to the
first sighting the controller took) and `arrive_s` (s from the start until the ball is within the step tolerance of the first target and stays so to
the end of that first stretch; inf: never); a trial that does not has none, so the swap axes pool only the trials that did.
Per push (bench/ballrun.py pushes: rested, then past FAR mm, until it rests again): `peak_mm`, `back_s` (inf: never rested again).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bench.ballrun import pushes, rests
from bench.card.trial import TILT_HZ, Trial
from host.base import tracking

HOLD_FROM_S = 2.0  # s after a move: the ball still travels and settles until then
SLIP_LO, SLIP_HI, SLIP_HALF = 8.0, 25.0, 0.1  # mm/s, mm/s, s
NEAR_CAP_DEG = 1.0
MIN_HOLD_S = 1.0  # a hold shorter than this has no rate


def speeds(t: NDArray[np.float64], p: NDArray[np.float64]) -> NDArray[np.float64]:
    """The ball's speed (mm/s) at each sighting, over the sightings within ±SLIP_HALF s of it."""
    a, b = np.searchsorted(t, t - SLIP_HALF), np.searchsorted(t, t + SLIP_HALF, side="right") - 1
    return np.linalg.norm(p[b] - p[a], axis=1) / np.maximum(t[b] - t[a], 1e-3)


def slips(t: NDArray[np.float64], v: NDArray[np.float64], a: float, b: float) -> int:
    """Times in (a, b] the speed went above SLIP_HI after having been below SLIP_LO."""
    n, slow = 0, False
    for s, u in zip(t, v, strict=True):
        if not a < s <= b:
            continue
        if u < SLIP_LO:
            slow = True
        elif u > SLIP_HI and slow:
            n, slow = n + 1, False
    return n


def _pushes(t: NDArray[np.float64], r: NDArray[np.float64]) -> list[dict[str, float]]:
    out = []
    for i, k in pushes(t, r):
        back = rests(t, r, k)
        out.append({"peak_mm": float(r[i : k + 1].max()), "back_s": float(t[k] - t[i]) if back else math.inf})
    return out


def _median(x: NDArray[np.float64]) -> float | None:
    return float(np.median(x)) if len(x) else None


def _tilt_fields(
    tr: Trial, rate: NDArray[np.float64], mag: NDArray[np.float64], a: float, b: float
) -> dict[str, float | None]:
    """The step's tilt numbers: jitter (rms rate of the hold), peak and the share of time near the cap (the whole step)."""
    w = (tr.tilt_t >= a) & (tr.tilt_t < b)
    h = (tr.tilt_t[1:] >= a + HOLD_FROM_S) & (tr.tilt_t[1:] < b)
    jitter = float(np.sqrt(np.mean(rate[h] ** 2))) if h.sum() >= MIN_HOLD_S * TILT_HZ else None
    peak = float(mag[w].max()) if w.any() else None
    near = float(100 * np.mean(mag[w] > tr.cap_deg - NEAR_CAP_DEG)) if w.any() else None
    return {"jitter_dps": jitter, "peak_tilt_deg": peak, "near_cap_pct": near}


def _step_fields(one: dict[str, Any] | None) -> dict[str, Any]:
    """step_score's numbers for a step of at least STEP_MIN_MM (none: no fields); a never is inf."""
    if one is None:
        return {}
    return {
        "d_mm": one["d_mm"],
        "settle_s": math.inf if one["settle_s"] is None else one["settle_s"],
        "overshoot_mm": one["overshoot_mm"],
        "exits": one["exits"],
        "reach_s": math.inf if one["reach_s"] is None else one["reach_s"],
    }


def _swap(tr: Trial) -> list[dict[str, float]]:
    """The new-ball row of a trial that begins on one (`meta.swap`): when the ball was first taken and when it first stayed on the first target."""
    if not tr.meta.get("swap"):
        return []
    t, p = tr.t, tr.xy
    if not len(t):
        return [{"catch_s": math.inf, "arrive_s": math.inf}]
    end = tr.marks[0][0] if tr.marks else tr.t_end
    n = int(np.searchsorted(t, end))
    at = tracking.settle_at(t[:n], np.hypot(*(p[:n] - tr.goal0).T), tracking.STEP_TOL_MM) if n else None
    return [{"catch_s": float(t[0]), "arrive_s": math.inf if at is None else at}]


def measure(tr: Trial) -> dict[str, Any]:
    """The trial's record: `steps` (one row per stretch), `pushes`, `tracking_lost`, `swap`, `seen_pct`, `secs`, `meta`."""
    t, p = tr.t, tr.xy
    starts = [0.0, *(m[0] for m in tr.marks)]
    ends = [*starts[1:], tr.t_end]
    goals = np.array([tr.goal0, *((x, y) for _, x, y in tr.marks)], float)
    first = float(t[0]) if len(t) else 0.0
    score = tracking.step_score(t, p, [(0.0, *tr.goal0), *tr.marks]) if len(t) >= 2 else {"each": []}
    by = {e["t_s"]: e for e in score["each"]}
    v = speeds(t, p) if len(t) else np.empty(0)
    rate = np.linalg.norm(np.diff(tr.tilt, axis=0), axis=1) * TILT_HZ if len(tr.tilt) > 1 else np.empty(0)
    mag = np.hypot(*tr.tilt.T) if len(tr.tilt) else np.empty(0)
    steps: list[dict[str, Any]] = []
    pushed: list[dict[str, float]] = []
    for a, b, g in zip(starts, ends, goals, strict=True):
        i0, i1 = np.searchsorted(t, a), np.searchsorted(t, b)
        ts, r = t[i0:i1], np.hypot(*(p[i0:i1] - g).T)
        if len(ts) < 2:
            continue
        steps.append(
            {
                "secs": b - a,
                "final_mm": float(np.median(r[ts >= ts[-1] - tracking.STEP_TAIL_S])),
                "hold_mm": _median(r[ts >= a + HOLD_FROM_S]),
                "hold_s": max(b - a - HOLD_FROM_S, 0.0),
                "slips": slips(t, v, a + HOLD_FROM_S, b),
                "far_mm": float(np.linalg.norm(p[i0:i1], axis=1).max()),
                "dropout_gap_s": float(np.diff(ts).max()),
                **_tilt_fields(tr, rate, mag, a, b),
                **_step_fields(by.get(round(a - first, 2))),
            }
        )
        pushed += _pushes(ts, r)
    lost = not len(t) or tr.t_end - float(t[-1]) > tracking.BALL_END_S or float(np.hypot(*p[-1])) > tr.edge_mm
    return {
        "meta": tr.meta,
        "secs": tr.t_end,
        "seen_pct": tr.seen_pct,
        "tracking_lost": bool(lost),
        "steps": steps,
        "pushes": pushed,
        "swap": _swap(tr),
    }
