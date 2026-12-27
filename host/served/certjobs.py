"""The certify planner's jobs on the served side: Walks is the planner thread's state (its own Safety for one motion space, the
planner's drive model warm), and its jobs judge a routine and plan the way home (a recording's files: host/served/runfiles.py RunFiles). The planner is started by its
factory name (host/safety/certify.py planner: "host.served.certjobs:Walks"), so the safety layer never imports this module."""

from __future__ import annotations

import warnings

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..safety.certify import Call
from host.session.homeplan import (
    home_plan,
)  # the certified, planned way home (host/session/homeplan.py), a small picklable plan
from ..safety import admission
from core.rig import rig_of


class Walks:
    """The worker's state (host/base/worker.py): its own Safety for the space `signature`."""

    def __init__(self, signature: str):
        from ..safety.guard import (
            Safety,
        )  # in the worker only: its collider, its kernels compiled  # lazy: defers numba/scipy

        self.safety = Safety(signature, walks=True)
        from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy

        try:
            model_for(
                rig_of()
            )  # the plans' drive model (compiled once: 1.4 s on felix), built with the worker, not in the first Go
        except Exception as e:  # noqa: BLE001 a warm-up only: plan_home builds it (and says why it cannot) when asked
            warnings.warn(f"certify: planner warm-up failed ({type(e).__name__}: {e})", stacklevel=2)

    def script_check(
        self, call: Call, params: dict[str, object], home: ArrayLike, rate: float, samples: NDArray[np.int32]
    ) -> dict[str, object]:
        """The routine of `params` (host/served/routinerun.py Loaded.params) about `home`, off the session's GIL: {bad: (s, pose) first outside the FAST
        wall | None, **scriptmath.speed} (the judgement: host/safety/admission.py script). The routine is its `samples` table, given whole with the call."""
        from host.routines.model import Routine  # lazy: defers scipy

        assert isinstance(params["dt_us"], int)
        script = Routine(np.asarray(samples, "<i4"), params["dt_us"]).script(f"routine {params['routine']}")
        return dict(admission.script(self.safety.mover, script, home, rate, params, call.cancelled, call.progress))

    def routine_compile(
        self, call: Call, gen: str, params: dict[str, object], home: ArrayLike, rate: float
    ) -> dict[str, object]:
        """Generator `gen` with `params` compiled (host/routines/compile.py) and its table judged about `home`, off the session's GIL:
        {samples, dt_us, recipe, roundtrip, check: {bad, peak, cap, k, accel}}. The walk is never cancelled (`cancelled` is never true): a Stop
        or a later start raises the worker's cancel mark above every call that is under way (host/base/worker.py), and a compile must not take that for
        its own cancel (a false "leaves the motion space"). The hub keeps the verdict with the routine it saves (host/routines/compiled.py): a run of it is not walked again (#419)."""
        from host.routines import compile as routine_compile  # lazy: defers scipy

        call.progress("compiling the routine", None)
        c = routine_compile.compile_routine(gen, params)  # RoutineError (a ValueError): the worker says it as a refusal
        check = admission.script(self.safety.mover, c.routine.script(), home, rate, {}, lambda: False, call.progress)
        return {
            "samples": c.routine.samples,
            "dt_us": c.routine.dt_us,
            "recipe": c.recipe,
            "roundtrip": c.roundtrip,
            "check": dict(check),
        }

    def plan_home(
        self, call: Call, start: ArrayLike, home: ArrayLike, rate: float, rig: dict, speed: float | None = None
    ) -> object:
        """The way home, planned and judged on `rig`: the session's twin's rig (its identified legs, when calibrated), not the served rig JSON
        (host/session policy: plant/plant.py builds the twin's rig from the calibration; `rig_of()` is the uncalibrated one).
        `speed` None: the fixed way (host/session/homeplan.py); a share: an explicit Go/park speed."""
        return home_plan(self.safety, rig, rate, start, home, speed, call.cancelled, call.progress)

    def move(self, call: Call, start: ArrayLike, target: ArrayLike, enter: bool = False) -> list[NDArray[np.float64]]:
        return self.safety.move(
            np.asarray(start, float), np.asarray(target, float), call.cancelled, call.progress, enter
        )
