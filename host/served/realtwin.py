"""The twin's facts a real session plans on (host/served/realsession.py drives; this is what it plans with): the Plant and Safety Balance
needs (nothing simulated)."""

from __future__ import annotations
import logging
from host import jsonlog


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts only (the ball, home, the motion space; nothing is simulated), and the ball's lag fit
    (evals/scenarios.py, kept): seconds of compute, done before the link is up or while the machine is not driven."""
    from plant.plant import Plant  # lazy: defers coal/mujoco/numba/scipy
    from host.session.simtrial import lag  # lazy: defers coal/mujoco/numba/scipy

    from ..safety.guard import Safety  # lazy: defers coal/numba/scipy

    plant = Plant(ball)
    safety = Safety(plant.signature, background=True)  # the stream walks and the sliders' ranges in the wall's child (host/served/realwall.py)
    try:
        lag(ball)
    except (
        RuntimeError
    ) as e:  # the simulated plant it is fitted on is not stamped for these assets (npm run space unfinished): moves do not need it; Balance asks for it and is refused with this reason
        jsonlog.event(logging.getLogger(__name__), logging.WARNING, "ball_lag_not_fitted", f"ball lag not fitted ({e}): Balance is unavailable until it is")
    return plant, safety
