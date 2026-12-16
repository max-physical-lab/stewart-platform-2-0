"""The scorecard's axes: each a statistic over a pool of trial records (bench/card/measure.py), with its direction and a bootstrap interval.

An axis is a distribution read at one point, never a pass line: the same pool gives final error's median and 90th percentile, and the share
within any tolerance is `share_within`. The pool's units: a step (final, hold, settle, overshoot, jitter, tilt, far), a push, a trial
(pass, tracking lost), a new ball (swap: only the trials that begin on one have a row). Rates (slips per minute, exits per step) are sums over sums. A value of inf (a step that never settled, a push that never
came back) is a value, not a gap: the quantile reads it as the worst there is.
The interval is a cluster bootstrap over trials (a trial's steps are not independent draws): BOOT resamples of the trials, 95 %.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

BOOT = 400
MIN_UNITS = (
    3  # trials an axis needs before its interval means anything (fewer: no interval, and no claim is made on that axis)
)
# The smallest difference an axis can tell, its measurement's resolution (not a goodness tolerance): camera noise at rest is under 1 mm,
# a settle time is read at the step score's sample rate, a rate of tilt over a 0.1 s window, a share of time in whole percent.
RESOLUTION = {"mm": 0.5, "s": 0.1, "1/min": 0.5, "deg/s": 0.5, "deg": 0.2, "%": 1.0, "1": 0.1, "share": 0.0}
Records = list[dict[str, Any]]


def quantile(v: list[float], q: float) -> float | None:
    """The q-quantile (0..1) with no interpolation, so an inf among the values cannot make a nan; None for no values."""
    return float(np.quantile(np.asarray(v, float), q, method="inverted_cdf")) if v else None


def _pool(recs: Records, key: str, where: str = "steps") -> list[float]:
    """The values of `key` over the pool `where` of the records. The step and push numbers are of the ball, so a trial that lost it (tracking lost: its
    later steps are a plate holding at its cap over no ball) gives none: the loss is the tracking_lost_rate axis's to say."""
    return [
        x[key]
        for r in recs
        if where == "swap" or not r["tracking_lost"]
        for x in r.get(where, [])
        if x.get(key) is not None
    ]


def _dist(key: str, q: float, where: str = "steps") -> Callable[[Records], float | None]:
    return lambda recs: quantile(_pool(recs, key, where), q)


def _ratio(num: str, den: str, scale: float = 1.0) -> Callable[[Records], float | None]:
    def f(recs: Records) -> float | None:
        kept = [
            s
            for r in recs
            if not r["tracking_lost"]
            for s in r["steps"]
            if s.get(den) is not None and s.get(num) is not None
        ]
        d, n = sum(s[den] for s in kept), sum(s[num] for s in kept)
        return None if d <= 0 else scale * n / d

    return f


def _mean(key: str) -> Callable[[Records], float | None]:
    return lambda recs: (sum(_pool(recs, key)) / len(_pool(recs, key))) if _pool(recs, key) else None


def passed(r: dict[str, Any]) -> bool:
    """The trial passes: tracking was not lost, and every step it was given to move settled (at least one step)."""
    moves = [s["settle_s"] for s in r["steps"] if "settle_s" in s]
    return not r["tracking_lost"] and bool(moves) and all(math.isfinite(x) for x in moves)


def _trial_rate(f: Callable[[dict[str, Any]], bool]) -> Callable[[Records], float | None]:
    return lambda recs: (sum(f(r) for r in recs) / len(recs)) if recs else None


TRIAL_LEVEL = frozenset(
    {"pass_rate", "tracking_lost_rate"}
)  # (these count every trial, the lost ones too; every other axis but the swap ones reads kept trials)


@dataclass(frozen=True)
class Axis:
    name: str
    unit: str
    better: int  # -1 lower is better, +1 higher
    value: Callable[[Records], float | None]
    front: bool  # in the Pareto comparison

    @property
    def floor(self) -> float:
        return RESOLUTION[self.unit]

    @property
    def censorable(self) -> bool:
        """The axis reads only the trials that kept the ball (a variant that loses it often is read on its easy trials: it can never win on this axis)."""
        return self.name not in TRIAL_LEVEL and not self.name.startswith("swap_")


AXES: tuple[Axis, ...] = (
    Axis("pass_rate", "share", +1, _trial_rate(passed), True),
    Axis("tracking_lost_rate", "share", -1, _trial_rate(lambda r: r["tracking_lost"]), True),
    Axis("final_mm_p50", "mm", -1, _dist("final_mm", 0.5), True),
    Axis("final_mm_p90", "mm", -1, _dist("final_mm", 0.9), False),
    Axis("hold_mm_p50", "mm", -1, _dist("hold_mm", 0.5), True),
    Axis("hold_mm_p90", "mm", -1, _dist("hold_mm", 0.9), False),
    Axis("settle_s_p50", "s", -1, _dist("settle_s", 0.5), True),
    Axis("settle_s_p90", "s", -1, _dist("settle_s", 0.9), False),
    Axis("overshoot_mm_p50", "mm", -1, _dist("overshoot_mm", 0.5), False),
    Axis("overshoot_mm_p90", "mm", -1, _dist("overshoot_mm", 0.9), True),
    Axis("slips_per_min", "1/min", -1, _ratio("slips", "hold_s", 60.0), True),
    Axis("exits_per_step", "1", -1, _mean("exits"), False),
    Axis("jitter_dps_p50", "deg/s", -1, _dist("jitter_dps", 0.5), True),
    Axis("jitter_dps_p90", "deg/s", -1, _dist("jitter_dps", 0.9), False),
    Axis("peak_tilt_deg_p90", "deg", -1, _dist("peak_tilt_deg", 0.9), True),
    Axis("near_cap_pct", "%", -1, _mean("near_cap_pct"), True),
    Axis("far_mm_p90", "mm", -1, _dist("far_mm", 0.9), False),
    Axis("dropout_gap_s_max", "s", -1, _dist("dropout_gap_s", 1.0), False),
    Axis("swap_catch_s_p50", "s", -1, _dist("catch_s", 0.5, "swap"), True),
    Axis("swap_catch_s_p90", "s", -1, _dist("catch_s", 0.9, "swap"), False),
    Axis("swap_arrive_s_p50", "s", -1, _dist("arrive_s", 0.5, "swap"), True),
    Axis("swap_arrive_s_p90", "s", -1, _dist("arrive_s", 0.9, "swap"), False),
    Axis("push_peak_mm_p90", "mm", -1, _dist("peak_mm", 0.9, "pushes"), False),
    Axis("push_back_s_p90", "s", -1, _dist("back_s", 0.9, "pushes"), True),
)
BY_NAME = {a.name: a for a in AXES}


def share_within(recs: Records, tol_mm: float, key: str = "final_mm") -> float | None:
    """The share of steps whose `key` is within `tol_mm`: the pass rate at any tolerance (the card holds no single one)."""
    v = _pool(recs, key)
    return None if not v else sum(x <= tol_mm for x in v) / len(v)


def interval(axis: Axis, recs: Records, seed: int = 0) -> tuple[float, float] | None:
    """The axis's 95 % cluster-bootstrap interval over the trials (None: the axis has no values, or fewer than MIN_UNITS trials give it one)."""
    if sum(axis.value([r]) is not None for r in recs) < MIN_UNITS:
        return None
    rng = np.random.default_rng(seed)
    draws = [
        x
        for _ in range(BOOT)
        if (x := axis.value([recs[i] for i in rng.integers(0, len(recs), len(recs))])) is not None
    ]
    return (quantile(draws, 0.025) or 0.0, quantile(draws, 0.975) or 0.0) if draws else None
