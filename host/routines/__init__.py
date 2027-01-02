"""Stewart's routines: the shared package (hwc.serve.routines) on this machine's six axes. What is Stewart's own: the excite generator (excite.py), the
stamp a routine is judged under (compiled.py) and the predicted tracking error (predict.py).

The core here is pure: no worker and no served module; it may use the session's pure script functions (the layer contract in pyproject.toml puts it above
the session and below the served machine). The checks that need the machine (the cranks' speed and acceleration, the motion space) are the served layer's."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from core import paths

AXES = ("x", "y", "z", "roll", "pitch", "yaw")  # offsets about home: mm, mm, mm, deg, deg, deg
SCHEMA, SCHEMA_V1 = (
    "sp2.routine/2",
    "sp2.routine/1",
)  # (v1: saved before routines carried their conditions: judged at its first run)
NOTES = {  # what `routines compile --help` says beside a generator's line (the pages' catalogue does not carry it)
    "waypoints": "x y z are offsets from home (z 0 = home height), not the absolute pose `move --target` takes. The plate lags its setpoint: a move's worst tracking "
    "error goes about in proportion to its speed (distance / move; no formula gives it in mm). On a simulated hub the answer's `predicted` says it per segment before "
    "any run: size each move by it (`--tol MM`: whether it holds, with a margin; new move = move x track_mm_max x margin / tol)"
}


@lru_cache(maxsize=1)
def generators() -> dict[str, Any]:
    """Every generator by name: the shared ones on these axes, and excite."""
    from hwc.serve.routines.generators import Axis, standard  # lazy: scipy

    from . import excite

    axes = tuple(Axis(n, "mm", 1000.0) if i < 3 else Axis(n, "deg", 180.0) for i, n in enumerate(AXES))
    shared = standard(axes, sweep_axis="z")
    return {name: g for name, g in {**shared, "excite": excite}.items()}


def kind():
    from hwc.serve.routines.model import Kind  # lazy: scipy

    from . import compiled

    return Kind(AXES, SCHEMA, compiled.problem_of, SCHEMA_V1)


def shelf():
    """The saved routines of this deployment's folder (every hub's: deploy/hooks/env.sh)."""
    from hwc.serve.routines.store import Shelf  # lazy: scipy

    return Shelf(paths.routines_dir(), kind())


def compile_routine(gen: str, params: dict[str, Any]):
    from hwc.serve.routines import compile as compiling  # lazy: scipy

    return compiling.compile_routine(generators(), AXES, gen, params)
