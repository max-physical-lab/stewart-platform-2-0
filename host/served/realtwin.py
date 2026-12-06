"""The twin's facts a real session plans on (host/served/realsession.py drives; this is what it plans with): the Plant and Safety Balance
needs. The real path loads MuJoCo models for planning (Plant), lazily, and steps no simulated machine: the ball lag is read from its
build product (host/machine/balllag.py), never fitted here."""

from __future__ import annotations
import logging
from host import jsonlog
from host.machine.balllag import ball_lag


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts (the ball, home, the motion space; no simulated machine is stepped), and a check that the ball's
    default lag is there to read (host/machine/balllag.py: the build product `npm run lag` wrote). Balance reads it at its start."""
    from plant.plant import Plant  # lazy: defers coal/mujoco/numba/scipy

    from ..safety.guard import Safety  # lazy: defers coal/numba/scipy

    plant = Plant(ball)
    safety = Safety(plant.signature, background=True)  # the stream walks and the sliders' ranges in the wall's child (host/served/realwall.py)
    try:
        ball_lag(ball)
    except RuntimeError as e:  # the product is missing or stale for these assets (`npm run lag` unfinished): moves do not need it; Balance reads it and is refused with this reason
        jsonlog.event(logging.getLogger(__name__), logging.WARNING, "ball_lag_not_fitted", f"ball lag not fitted ({e}): Balance is unavailable until it is")
    except BaseException:  # (a file that does not parse: the wall's process is not left to the garbage collector, #398)
        safety.close()
        raise
    return plant, safety


def shared() -> None:
    """What every session of this process shares, built before its heap is frozen (host/base/heap.py, the first open): the twin's and the
    guard's modules and the motion space's collider (space/runtime.py server: the process's one)."""
    import plant.plant  # noqa: F401  # lazy: defers coal/mujoco/numba/scipy
    from space.runtime import server  # lazy: defers coal/numba

    from ..safety import guard  # noqa: F401  # lazy: defers coal/numba/scipy

    server()
