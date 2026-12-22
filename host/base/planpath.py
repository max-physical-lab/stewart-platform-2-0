"""Plans through waypoints, one after another, at rest at each: the composition a plan_path returns and the
zeros gate walks (host/cal/zerogate.py). Pure: the plans are asked only for start/end/T/Tmin/binding and a
call/rate, so no planner or dynamics module is loaded to name the composition."""

from __future__ import annotations

import numpy as np


class Path:
    """Plans through waypoints, one after another, at rest at each (a way out from a rest
    outside the motion space: host/safety/guard.py, host/safety/escape.py): a Plan's interface."""

    def __init__(self, plans):
        self.plans = plans
        self.start, self.end = plans[0].start, plans[-1].end
        self.T, self.Tmin = sum(p.T for p in plans), sum(p.Tmin for p in plans)
        self.binding = max(plans, key=lambda p: p.Tmin).binding

    def _at(self, t: float):
        for p in self.plans[:-1]:
            if t < p.T:
                return p, t
            t -= p.T
        return self.plans[-1], t

    def __call__(self, t: float) -> np.ndarray:
        p, s = self._at(t)
        return p(min(s, p.T))

    def rate(self, t: float) -> np.ndarray:
        p, s = self._at(t)
        return p.rate(s)
