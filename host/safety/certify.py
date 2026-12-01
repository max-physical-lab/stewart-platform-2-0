"""The motion space's slow questions, answered in a process of its own (host/worker.py): a way out of a rest outside the space walked
on the meshes (4–16 s on felix, longer on a loaded laptop), a script's check, the way home planned, a recorded run's file. The host's
tick must not wait on them (coal holds the GIL through each query: on a thread of the server the plant ran at 0.68 of its idle speed
while a way out was walked). One worker per motion space (`Walks`: its own Safety and collider), shared by every session of the
process, at the default QoS class: someone always waits on a way out while the machine only holds still (at utility, an overloaded
felix crawled for minutes). A command waiting on a call (a Go, a script's start: host/served/realmove.py, realscripts.py) is said in
the frames as `certifying` (`Watch`); one stuck past GRACE after it was cancelled has its child restarted (host/worker.py).
"""

from __future__ import annotations

import atexit
import math
import warnings
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray

from ..worker import DEFAULT, CallFuture, Worker

if TYPE_CHECKING:
    from ..tapes.runlog import RunLog

GRACE = 5.0  # s a cancelled walk gets to stop at its next sample before its worker is restarted


class Call(Protocol):
    """The call a worker runs (host/worker.py _Call): its cancel flag and its progress hearer."""

    def cancelled(self) -> bool: ...

    def progress(self, stage: str, fraction: float) -> None: ...


def speed_ceiling(params: dict[str, object]) -> float | None:
    """The script's speed ceiling (deg/s) from the page's params: a finite number >= 0 (0: the host's ceiling), or absent (None). Anything else is a ValueError (an assert would vanish under -O)."""
    v = params.get("vmax")
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v < math.inf:  # a negative cap would certify with no limit
        raise ValueError(f"vmax must be a finite number >= 0 (deg/s; 0: the host's ceiling) or absent, got {v!r}")
    return float(v)


def at(stage: str, fraction: float) -> dict[str, object]:
    """A walk's progress as the frames say it: {stage, percent}."""
    return {"stage": stage, "percent": round(100 * min(max(fraction, 0.0), 1.0))}


@dataclass
class Watch:
    """A worker call a command waits for (host/served/realmove.py: a Go certified and planned), said in the frames (`certifying`,
    host/served/realframe.py): host/served/realscripts.py `_ask` sets its future and hands the call's progress to it (the reader thread
    writes `at` whole)."""
    about: dict[str, object]
    worker: Worker
    future: CallFuture | None = None
    at: dict[str, object] = field(default_factory=dict)

    def progress(self, stage: str, fraction: float) -> None:
        self.at = at(stage, fraction)

    def state(self) -> dict[str, object]:
        """What is certified, and its stage: the walk's own, or until it reports one, why it has not started."""
        waits = self.worker.waiting(self.future) if self.future is not None and not self.at else None
        return {**self.about, **({"stage": waits} if waits else self.at)}


class Walks:
    """The worker's state (host/worker.py): its own Safety for the space `signature`."""

    def __init__(self, signature: str):
        from .guard import Safety  # in the worker only: its collider, its kernels compiled
        self.safety = Safety(signature, walks=True)
        from ..dynamics import model_for
        from core.rig import rig_of
        try:
            model_for(rig_of())  # the plans' drive model (compiled once: 1.4 s on felix), built with the worker, not in the first Go
        except Exception as e:  # a warm-up only: plan_home builds it (and says why it cannot) when asked
            warnings.warn(f"certify: planner warm-up failed ({type(e).__name__}: {e})", stacklevel=2)

    def script_check(self, call: Call, name: str, params: dict[str, object], home: ArrayLike, rate: float) -> dict[str, object]:
        """Script `name` about `home`, off the session's GIL: {bad: (s, pose) first outside the FAST wall | None, **scriptgen.speed}."""
        from space.space import FAST  # in the worker only

        from ..served import realscripts
        from .. import scriptgen
        script = realscripts.build(name, params)
        times, poses = realscripts.trajectory(script, home, rate)
        m = self.safety.mover
        m.reset()
        for t, pose in zip(times, poses, strict=True):
            if call.cancelled() or m.check(pose, FAST) is not None:
                return {"bad": (t, pose.tolist()), "peak": 0.0, "cap": 0.0, "k": 1.0}
        return {"bad": None, **scriptgen.speed(script, home, rate, speed_ceiling(params))}

    def plan_home(self, call: Call, start: ArrayLike, home: ArrayLike, rate: float, speed: float = 0.5) -> object:
        from core.rig import rig_of

        from ..served.realtwin import home_plan  # the certified, planned way home (host/served/realtwin.py), a small picklable plan
        return home_plan(self.safety, rig_of(), rate, start, home, speed, call.cancelled, call.progress)

    def save_run(self, call: Call, run: RunLog, trim: object, name: str, label: str, meta: dict[str, object], out: str,
                 sent: list[object] | None = None, tapes: str | None = None) -> dict[str, object]:
        from ..served import realrecord  # a recorded run's file, made here (host/served/realrecord.py make), in the session's folders
        return realrecord.make(run, trim, name, label, meta, out, sent, tapes)

    def move(self, call: Call, start: ArrayLike, target: ArrayLike, enter: bool = False) -> list[NDArray[np.float64]]:
        return self.safety.move(np.asarray(start, float), np.asarray(target, float), call.cancelled, call.progress,
                                enter)


_workers: dict[str, Worker] = {}  # per motion space: the process's sessions share it (a rebuild keeps it)


def worker(signature: str) -> Worker:
    if signature not in _workers:
        for old in _workers.values():  # npm run space since: the old space's is moot
            old.close()
        _workers.clear()
        _workers[signature] = Worker("host.safety.certify:Walks", signature, qos=DEFAULT)
    return _workers[signature]


def _close() -> None:
    for w in _workers.values():
        w.close()
    _workers.clear()


atexit.register(_close)
