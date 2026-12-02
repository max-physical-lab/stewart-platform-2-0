"""The certify worker's jobs on the served side: Walks is the worker process's state (its own Safety for one motion space, the
planner's drive model warm), and its jobs build a script, plan the way home and make a recording's file. The worker is started by its
factory name (host/safety/certify.py worker: "host.served.certjobs:Walks"), so the safety layer never imports this module."""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..safety.certify import Call
from host.session.homeplan import home_plan  # the certified, planned way home (host/session/homeplan.py), a small picklable plan
from ..safety import admission
from core.rig import rig_of

if TYPE_CHECKING:
    from ..tapes.runlog import RunLog


class Walks:
    """The worker's state (host/base/worker.py): its own Safety for the space `signature`."""

    def __init__(self, signature: str):
        from ..safety.guard import Safety  # in the worker only: its collider, its kernels compiled  # lazy: defers coal/numba/scipy
        self.safety = Safety(signature, walks=True)
        from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy
        try:
            model_for(rig_of())  # the plans' drive model (compiled once: 1.4 s on felix), built with the worker, not in the first Go
        except Exception as e:  # noqa: BLE001 a warm-up only: plan_home builds it (and says why it cannot) when asked
            warnings.warn(f"certify: planner warm-up failed ({type(e).__name__}: {e})", stacklevel=2)

    def script_check(self, call: Call, name: str, params: dict[str, object], home: ArrayLike, rate: float) -> dict[str, object]:
        """Script `name` about `home`, off the session's GIL: {bad: (s, pose) first outside the FAST wall | None, **scriptmath.speed}
        (the judgement: host/safety/admission.py script)."""
        from . import realscripts  # lazy: importing source installs its recorder

        script = realscripts.build(name, params)
        return dict(admission.script(self.safety.mover, script, home, rate, params, call.cancelled, call.progress))

    def plan_home(self, call: Call, start: ArrayLike, home: ArrayLike, rate: float, rig: dict, speed: float = 0.5) -> object:
        """The way home, planned and judged on `rig`: the session's twin's rig (its identified legs, when calibrated), not the served rig JSON
        (host/session policy: plant/plant.py builds the twin's rig from the calibration; `rig_of()` is the uncalibrated one)."""
        return home_plan(self.safety, rig, rate, start, home, speed, call.cancelled, call.progress)

    def save_run(self, call: Call, run: RunLog, trim: object, name: str, label: str, meta: dict[str, object], out: str,
                 sent: list[object] | None = None, tapes: str | None = None, events: list[dict] | None = None,
                 events_dropped: int = 0) -> dict[str, object]:
        from . import realrecord  # a recorded run's file, made here (host/served/realrecord.py make), in the session's folders  # lazy: defers cv2/numba
        return realrecord.make(run, trim, name, label, meta, out, sent, tapes, events, events_dropped)

    def reindex(self, call: Call, out: str) -> None:
        """The replay page's list of the runs folder made again (hwc parses every document of it: off the session's GIL)."""
        from .tape_export import reindex  # lazy: its IK and FK load in the worker

        reindex(Path(out))

    def move(self, call: Call, start: ArrayLike, target: ArrayLike, enter: bool = False) -> list[NDArray[np.float64]]:
        return self.safety.move(np.asarray(start, float), np.asarray(target, float), call.cancelled, call.progress,
                                enter)

