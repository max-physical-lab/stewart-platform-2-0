"""Motion: the host mode for an operator's commands (control page Stream and Move).

    stream(pose)  slider poses -> the stream filter (host/setpoint.py) -> a
                  setpoint every tick
    move(...)     a planned minimum-jerk move (host/plan.py) from the
                  host's setpoint at rest (refused while it still moves);
                  at its end the stream filter holds the target. A stream
                  command cuts a move short where it is, at its speed.

The filter and the planner have models of their own (host/dynamics.py).
"""

from __future__ import annotations

import numpy as np

from balance.kin import ZERO

from .dynamics import Dynamics
from .plan import Path, Plan, plan_path
from .streambudget import StreamBudget
from .setpoint import StreamFilter


def as_pose(x) -> np.ndarray:
    """A pose from outside (a page): 6 finite numbers [mm, deg], else ValueError."""
    p = np.asarray(x, float)
    if p.shape != (6,) or not np.isfinite(p).all():
        raise ValueError(f"pose {x!r}: want 6 finite numbers [x, y, z mm, roll, pitch, yaw deg]")
    return p


class Motion:
    def __init__(self, rig: dict, rate: float, start=ZERO):
        self.rate = rate
        self.planner = Dynamics(rig)
        budget, check = StreamBudget(Dynamics(rig), rate), []  # check: the refused stream's own model, built when first asked

        def holds(pose) -> bool:
            if not check:
                check.append(Dynamics(rig))
            return budget.holds(pose, check[0])
        self.filter = StreamFilter(budget, start, holds=holds)
        self.plan: Plan | Path | None = None
        self.t0 = 0.0  # host time the plan started
        self.t = 0.0  # host time of the last tick
        self.last = np.array(start, float)  # the last setpoint given

    def pose(self, t: float, host) -> np.ndarray:
        self.t = t
        if self.plan is not None and t < self.t0 + self.plan.T:
            self.last = self.plan(t - self.t0)
        else:
            if self.plan is not None:  # hand over, at rest
                self.filter.reset(self.plan.end)
                self.plan = None
            self.last = self.filter.at(t)
        return self.last

    def stream(self, pose) -> None:
        if self.plan is not None:  # take over mid-move at the move's own velocity
            self.filter.reset(self.last, self.plan.rate(self.t - self.t0))
            self.plan = None
        self.filter.set(pose)

    def move(self, start, target, speed: float, t0: float, via=()) -> Plan | Path:
        """Plan and start a move from the host's setpoint `start`, at rest, through the
        waypoints `via` (a way out's), its first tick at host time `t0` (the next: self.t
        is the last tick Motion drove, stale while it was not the host's mode)."""
        if self.plan is not None or self.filter.moving():
            raise ValueError("still moving: Go again once it has settled")
        self.plan = plan_path(self.planner, self.rate, [start, *via, target], speed)
        self.t0 = self.t = t0
        return self.plan

    def target(self) -> np.ndarray:
        """Where it is headed: the move's end, else the stream's target."""
        return self.plan.end if self.plan is not None else self.filter.target

    def progress(self) -> dict | None:
        if self.plan is None or self.plan.T <= 0:
            return None
        return {"progress": min(1.0, (self.t - self.t0) / self.plan.T), "T": self.plan.T}
