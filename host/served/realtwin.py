"""The twin's facts a real session plans on (host/served/realsession.py drives; this is what it plans with): the rig, the Plant and Safety Balance
needs (nothing simulated), and the certified, planned way home."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import ArrayLike


if TYPE_CHECKING:
    from ..safety.guard import Safety


def rig_of() -> dict[str, Any]:
    from space.scene import ASSETS

    return json.loads((ASSETS / "rig.json").read_text())


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts only (the ball, home, the motion space; nothing is simulated), and the ball's lag fit
    (evals/scenarios.py, kept): seconds of compute, done before the link is up or while the machine is not driven."""
    from plant.plant import Plant
    from host.simtrial import lag

    from ..safety.guard import Safety

    plant = Plant(ball)
    safety = Safety(plant.signature, background=True)  # the stream walks and the sliders' ranges in the wall's child (host/served/realwall.py)
    try:
        lag(ball)
    except RuntimeError as e:  # the simulated plant it is fitted on is not stamped for these assets (npm run space unfinished): moves do not need it; Balance asks for it and is refused with this reason
        print(f"ball lag not fitted ({e}): Balance is unavailable until it is", flush=True)
    return plant, safety


def home_plan(safety: Safety, rig: dict[str, Any], rate: float, start: ArrayLike, home: ArrayLike, speed: float = 0.5,
              cancelled: Callable[[], bool] = lambda: False, progress: Callable[[str, float], None] | None = None):
    """The way from `start` to `home` certified in the motion space (host/safety/guard.py move: ValueError if it leaves it) and planned
    (host/plan.py plan_path, at `speed` of the fastest: half for a way home, a page's Go sets its own); its crank acceleration at the tick
    is held to the cap here (X68, host/safety/accel.py: ValueError, refused before it runs; the runtime guard in realrun is the detector).
    `progress(stage, fraction)` hears each stage (a way out's walk its own: host/safety/guard.py), `cancelled()` stops a way out between samples."""
    from ..safety.accel import check_poses, ticks
    from ..dynamics import model_for
    from ..plan import plan_path

    say = progress or (lambda stage, fraction: None)
    say("certifying the way", 0.0)
    pts = safety.move(np.asarray(start, float), np.asarray(home, float), cancelled, progress)
    say("timing the move", 0.0)
    plan = plan_path(model_for(rig), rate, [np.asarray(start, float), *pts[1:]], speed)
    say("checking the cranks' acceleration", 0.0)
    check_poses(rig, ticks(plan, rate), rate, "the way there")
    return plan
