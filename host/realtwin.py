"""The twin's facts a real session plans on (host/realsession.py drives; this is what it plans with): the rig, the Plant and Safety Balance
needs (nothing simulated), and the certified, planned way home."""

from __future__ import annotations

import json

import numpy as np


def rig_of() -> dict:
    from space.scene import ASSETS  # noqa: PLC0415

    return json.loads((ASSETS / "rig.json").read_text())


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts only (the ball, home, the motion space; nothing is simulated), and the ball's lag fit
    (balance/scenarios.py, kept): seconds of compute, done before the link is up or while the machine is not driven."""
    from balance.plant import Plant  # noqa: PLC0415
    from balance.scenarios import lag  # noqa: PLC0415

    from .safety import Safety  # noqa: PLC0415

    plant = Plant(ball)
    safety = Safety(plant.signature, background=True)  # the stream walks and the sliders' ranges in the wall's child (host/realwall.py)
    try:
        lag(ball)
    except RuntimeError as e:  # the simulated plant it is fitted on is not stamped for these assets (npm run space unfinished): moves do not need it; Balance asks for it and is refused with this reason
        print(f"ball lag not fitted ({e}): Balance is unavailable until it is", flush=True)
    return plant, safety


def home_plan(safety, rig: dict, rate: float, start, home, speed: float = 0.5):
    """The way from `start` to `home` certified in the motion space (host/safety.py move: ValueError if it leaves it) and planned
    (host/plan.py plan_path, at `speed` of the fastest: half for a way home, a page's Go sets its own); its crank acceleration at the tick
    is held to the cap here (X68, host/accel_check.py: ValueError, refused before it runs; the runtime guard in realrun is the detector)."""
    from .accel_check import check_poses  # noqa: PLC0415
    from .motion import Motion  # noqa: PLC0415
    from .plan import plan_path  # noqa: PLC0415

    pts = safety.move(np.asarray(start, float), np.asarray(home, float))
    plan = plan_path(Motion(rig, rate).planner, rate, [np.asarray(start, float), *pts[1:]], speed)
    check_poses(rig, [plan(i / rate) for i in range(int(plan.T * rate) + 1)], rate, "the way there")
    return plan
