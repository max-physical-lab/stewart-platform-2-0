"""Go on the served machine (host/reallive.py): {type: move, target, speed}, the minimum-jerk move of host/plan.py.

The same planning the simulated Go uses (host/commands.py go): the certified way from the setpoint to `target` in the motion space (a rest
outside it is left by its way out: host/safety.py move), planned at `speed` (0 < speed <= 1: the share of the fastest move the drives allow,
host/plan.py: T = Tmin / speed) and run as the host's mode `Go` from the tick that installs it. Certified and planned in the certify worker's
process (host/certify.py: on this process's GIL the tick would be made late by seconds), under what host/realscripts.py asks of a start: the
machine on and its pose known, nothing already running, the lease the page's. The move ends in a Hold at its target the moment its time
is up (`RealLive._watch`), or when its page is gone, a Stop comes, or the machine leaves `on`."""

from __future__ import annotations

import numpy as np

from . import certify
from .poseio import as_pose
from .rigdata import MOVE_SPEED
from .realscripts import _ask
from .scriptrun import ScriptRun


class Go:
    """Host mode: `plan` (host/plan.py Plan or Path) from host time t0, then the watchdog holds where it ends."""

    def __init__(self, plan, t0: float):
        self.plan, self.t0 = plan, t0

    def pose(self, t: float, host) -> np.ndarray:
        return self.plan(min(max(t - self.t0, 0.0), self.plan.T))

    def over(self, t: float) -> bool:
        return t - self.t0 >= self.plan.T

    def state(self, t: float) -> dict:
        """The frame's `move` (host/report.py's: progress 0..1, its length T s)."""
        return {"progress": 1.0 if self.plan.T <= 0 else min(1.0, max(0.0, (t - self.t0) / self.plan.T)), "T": self.plan.T}


def start(live, page, msg: dict) -> None:
    """A move's start, refused (ValueError) before anything changes: a pose and a speed, the machine on, nothing running, the way
    certified. Then it is the host's under `page`'s lease, and the page is told {planned: T, Tmin, binding, dry}; with `dry: true`
    the move is planned and told only."""
    speed = msg.get("speed", MOVE_SPEED["platform"])  # the one share of the budget (host/rigdata.py MOVE_SPEED)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed <= 1:
        raise ValueError(f"speed {speed!r}: want 0 < speed <= 1 (of the fastest move)")
    target = as_pose(msg.get("target"))
    dry = msg.get("dry") is True  # only planned and said (planned, dry): nothing is driven (the page's "how long would it take")
    s = live.session
    if isinstance(s.host.mode, (Go, ScriptRun)):
        raise ValueError("still moving: Stop it, or wait for it to end")
    s.require_on()
    p = s.ready()[0]
    epoch = live._stop_epoch  # (a Stop from now on voids this Go, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # what the certification starts from: `drive` looks at it again
    plan, rep = _ask(certify.worker(p.signature), "plan_home", since, target, s.runner.rate, float(speed), True)
    if not dry:
        live.drive(page, Go(plan, s.runner.next), None, since, epoch)
        s.mode = "move"
        s.log.add("move", target=target.tolist(), speed=float(speed), T=plan.T)
    live._out({"type": "planned", "to": page, "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding, "dry": dry, **rep})
