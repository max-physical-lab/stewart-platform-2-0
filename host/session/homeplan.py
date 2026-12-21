"""The certified, planned way home of a session: the one the real machine's session plans (host/served/realsession.py, host/served/certjobs.py)
and the simulation's script starts with (host/session/simulate.py). Certified in the motion space, timed by the rate's plan, and the crank
acceleration at the tick held to the cap before anything runs."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike

from host.base.rigdata import WAY_SPEED


if TYPE_CHECKING:
    from ..safety.guard import Safety


def home_plan(
    safety: Safety,
    rig: dict[str, Any],
    rate: float,
    start: ArrayLike,
    home: ArrayLike,
    speed: float = WAY_SPEED,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[str, float | None], None] | None = None,
):
    """The way from `start` to `home` certified in the motion space (host/safety/guard.py move: ValueError if it leaves it) and planned
    (host/rules/plan.py plan_path, at `speed` of the fastest: WAY_SPEED for a way home, a page's Go sets its own); its crank acceleration at the tick
    is held to the cap here (host/safety/accel.py: ValueError, refused before it runs; the runtime guard, the daemon's (seen as telemetry in host/served/rtrun.py), is the detector).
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
    plan = plan_path(model_for(rig), rate, [np.asarray(start, float), *pts[1:]], speed)
    say("checking the cranks' acceleration", None)
    admission.move(rig, plan, rate, "the way there")  # the judge: host/safety/admission.py
    return plan
