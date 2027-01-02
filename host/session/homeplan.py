"""The certified, planned way home of a session: the one the real machine's session plans (host/served/realsession.py, host/served/certjobs.py)
and the simulation's script starts with (host/session/simulate.py). Certified in the motion space, timed by the rate's plan, and the crank
acceleration at the tick held to the cap before anything runs.

One owner for every fixed way (a way home, a way to the park pose): with no `speed` given it is timed for the plate
(host/base/rigdata.py WAY_V_*, WAY_A_*), the same in every mode; with a `speed` (an operator's explicit share on a
`move` or a `park`) it is timed by that share of the fastest move the motors allow. No caller carries a speed of its own
for a fixed way."""

from __future__ import annotations

from collections.abc import Callable
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike

from host.base.rigdata import WAY_A_DEG_S2, WAY_A_MM_S2, WAY_V_DEG_S, WAY_V_MM_S


if TYPE_CHECKING:
    from ..safety.guard import Safety


def _fixed_s(a, b) -> float:
    """The least duration (s) of one leg a -> b under the plate's limits: minimum jerk from rest to
    rest peaks at 1.875·d/T (speed) and 5.7735·d/T² (acceleration), translation the norm of x,y,z
    (mm) and tilt the norm of roll,pitch,yaw (deg)."""
    d = np.asarray(b, float) - np.asarray(a, float)
    dt, dr = float(np.linalg.norm(d[:3])), float(np.linalg.norm(d[3:]))
    return max(
        1.875 * dt / WAY_V_MM_S,
        float(np.sqrt(5.7735 * dt / WAY_A_MM_S2)),
        1.875 * dr / WAY_V_DEG_S,
        float(np.sqrt(5.7735 * dr / WAY_A_DEG_S2)),
    )


def home_plan(
    safety: Safety,
    rig: dict[str, Any],
    rate: float,
    start: ArrayLike,
    home: ArrayLike,
    speed: float | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[str, float | None], None] | None = None,
):
    """The way from `start` to `home` certified in the motion space (host/safety/guard.py move: ValueError if it leaves it) and planned
    (host/rules/plan.py plan_path); its crank acceleration at the tick is held to the cap here (host/safety/accel.py: ValueError, refused
    before it runs; the runtime guard, the daemon's (seen as telemetry in hwc/serve/machine/runner.py), is the detector).
    `speed` None (the fixed way): each leg takes at least `_fixed_s` (the plate's limits), and never less than the motors need (Tmin);
    a `speed` in (0, 1]: that share of the fastest move (an explicit Go/park speed).
    `progress(stage, fraction)` hears each stage (a way out's walk its own: host/safety/guard.py; fraction None: a stage not measured), `cancelled()`
    stops a way out between samples."""
    from ..safety import admission
    from host.rules.dynamics import model_for
    from host.rules.plan import plan_path

    say = progress or (lambda stage, fraction: None)
    say("certifying the way", 0.0)
    pts = safety.move(np.asarray(start, float), np.asarray(home, float), cancelled, progress)
    say(
        "timing the move", None
    )  # (not measured: its name only, no percent: the frames must not show a stage's 100 % through it)
    points = [np.asarray(start, float), *pts[1:]]
    dyn = model_for(rig)
    if speed is None:
        plan = plan_path(dyn, rate, points, 1.0, floors=[_fixed_s(a, b) for a, b in pairwise(points)])
    else:
        plan = plan_path(dyn, rate, points, speed)
    say("checking the cranks' acceleration", None)
    admission.move(rig, plan, rate, "the way there")  # the judge: host/safety/admission.py
    return plan
