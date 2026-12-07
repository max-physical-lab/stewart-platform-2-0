"""The certify worker's jobs on the served side: Walks is the worker process's state (its own Safety for one motion space, the
planner's drive model warm), and its jobs judge a routine, plan the way home and make a recording's file. The worker is started by its
factory name (host/safety/certify.py worker: "host.served.certjobs:Walks"), so the safety layer never imports this module."""

from __future__ import annotations

import hashlib
import warnings
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..safety.certify import Call
from host.base.rigdata import WAY_SPEED
from host.session.homeplan import home_plan  # the certified, planned way home (host/session/homeplan.py), a small picklable plan
from ..safety import admission
from space.walkrun import WalkPool  # the walk's helper processes (space/walkrun.py)
from core.rig import rig_bytes, rig_of

if TYPE_CHECKING:
    from ..tapes.runlog import RunLog

JUDGED_KEEP = 16  # routine walks a worker remembers (#419: a 120 s routine's walk is ~71 s on felix)


def routine_key(samples: ArrayLike, dt_us: int, home: ArrayLike, rate: float, params: dict[str, object]) -> tuple:
    """What a routine's walk (admission.script) is a function of in one worker (its space is the worker's `signature`): the table's bytes,
    its sample period, home, the tick rate, the speed ceiling, and the served rig's bytes (scriptmath.speed reads the drive's ceiling from
    it at every call: a rig rebuilt under a running worker is a new key). Not its name, id or amp: the table is already scaled by amp."""
    table = hashlib.sha256(np.ascontiguousarray(samples, "<i4").tobytes()).hexdigest()
    rig = hashlib.sha256(rig_bytes()).hexdigest()
    return table, int(dt_us), tuple(float(x) for x in np.asarray(home, float)), float(rate), admission.speed_ceiling(params), rig


class Walks:
    """The worker's state (host/base/worker.py): its own Safety for the space `signature`."""

    uncancellable = frozenset(
        {"save_run", "reindex"}
    )  # a Stop's cancel mark (an id high-water mark) must not skip these when they queue behind a longer call: a run's files would be lost

    pool: WalkPool | None = None  # a long walk's helper processes (set by __init__; a Walks made without it walks in this process)

    def __init__(self, signature: str):
        from ..safety.guard import Safety  # in the worker only: its collider, its kernels compiled  # lazy: defers coal/numba/scipy

        self.safety = Safety(signature, walks=True)
        self.pool = WalkPool(self.safety.srv.signature)  # a routine's walk is ~10 s of one process: its samples go to children (SP2_WALK_PROCS: 0 = none)
        self.judged: OrderedDict[tuple, dict[str, object]] = OrderedDict()  # routine walks that passed, by routine_key (#419): a compile's
        # walk at amp 1 and every run's are remembered, so the same table about the same home is walked once per worker
        from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy

        try:
            model_for(rig_of())  # the plans' drive model (compiled once: 1.4 s on felix), built with the worker, not in the first Go
        except Exception as e:  # noqa: BLE001 a warm-up only: plan_home builds it (and says why it cannot) when asked
            warnings.warn(f"certify: planner warm-up failed ({type(e).__name__}: {e})", stacklevel=2)

    def script_check(self, call: Call, params: dict[str, object], home: ArrayLike, rate: float, samples: NDArray[np.int32]) -> dict[str, object]:
        """The routine of `params` (host/served/routinerun.py Loaded.params) about `home`, off the session's GIL: {bad: (s, pose) first outside the FAST
        wall | None, **scriptmath.speed} (the judgement: host/safety/admission.py script). The routine is its `samples` table, given whole with the call."""
        from host.routines.model import Routine  # lazy: defers scipy

        assert isinstance(params["dt_us"], int)
        key = routine_key(samples, params["dt_us"], home, rate, params)
        if (hit := self.judged.get(key)) is not None:
            self.judged.move_to_end(key)
            return dict(hit)
        script = Routine(np.asarray(samples, "<i4"), params["dt_us"]).script(f"routine {params['routine']}")
        got = dict(admission.script(self.safety.mover, script, home, rate, params, call.cancelled, call.progress, self.pool))
        self._remember(key, got)
        return got

    def _remember(self, key: tuple, judged: dict[str, object]) -> None:
        """A routine walk that passed (a refused or cancelled one is walked again: a cancel's `bad` is where it stopped, not the table's)."""
        if judged["bad"] is not None:
            return
        self.judged[key] = dict(judged)
        self.judged.move_to_end(key)
        while len(self.judged) > JUDGED_KEEP:
            self.judged.popitem(last=False)

    def routine_compile(self, call: Call, gen: str, params: dict[str, object], home: ArrayLike, rate: float) -> dict[str, object]:
        """Generator `gen` with `params` compiled (host/routines/compile.py) and its table judged about `home` at amp 1, off the session's GIL:
        {samples, dt_us, recipe, roundtrip, check: {bad, peak, cap, k, accel}}. The walk is never cancelled (`cancelled` is never true): a Stop
        or a later start raises the worker's cancel mark above every call that is under way (host/base/worker.py), and a compile must not take that for
        its own cancel (a false "leaves the motion space"). Its walk is remembered (`judged`): a run of the same table at amp 1 is not walked again (#419)."""
        from host.routines import compile as routine_compile  # lazy: defers scipy

        call.progress("compiling the routine", None)
        c = routine_compile.compile_routine(gen, params)  # RoutineError (a ValueError): the worker says it as a refusal
        check = admission.script(self.safety.mover, c.routine.script(), home, rate, {}, lambda: False, call.progress, self.pool)
        self._remember(routine_key(c.routine.samples, c.routine.dt_us, home, rate, {}), dict(check))  # (a run at amp 1 is not walked again)
        return {"samples": c.routine.samples, "dt_us": c.routine.dt_us, "recipe": c.recipe, "roundtrip": c.roundtrip, "check": dict(check)}

    def plan_home(self, call: Call, start: ArrayLike, home: ArrayLike, rate: float, rig: dict, speed: float = WAY_SPEED) -> object:
        """The way home, planned and judged on `rig`: the session's twin's rig (its identified legs, when calibrated), not the served rig JSON
        (host/session policy: plant/plant.py builds the twin's rig from the calibration; `rig_of()` is the uncalibrated one)."""
        return home_plan(self.safety, rig, rate, start, home, speed, call.cancelled, call.progress)

    def save_run(
        self,
        call: Call,
        run: RunLog,
        trim: object,
        name: str,
        label: str,
        meta: dict[str, object],
        out: str,
        sent: list[object] | None = None,
        tapes: str | None = None,
        events: list[dict] | None = None,
        events_dropped: int = 0,
    ) -> dict[str, object]:
        from . import realrecord  # a recorded run's file, made here (host/served/realrecord.py make), in the session's folders  # lazy: defers cv2/numba

        return realrecord.make(run, trim, name, label, meta, out, sent, tapes, events, events_dropped)

    def reindex(self, call: Call, out: str) -> None:
        """The replay page's list of the runs folder made again (hwc parses every document of it: off the session's GIL)."""
        from .tape_export import reindex  # lazy: its IK and FK load in the worker

        reindex(Path(out))

    def move(self, call: Call, start: ArrayLike, target: ArrayLike, enter: bool = False) -> list[NDArray[np.float64]]:
        return self.safety.move(np.asarray(start, float), np.asarray(target, float), call.cancelled, call.progress, enter)
