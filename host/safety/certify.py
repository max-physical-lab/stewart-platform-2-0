"""The motion space's slow questions, answered in a process of its own (host/base/worker.py): a way out of a rest outside the space walked
on the meshes (4–16 s on felix, longer on a loaded laptop), a script's check, the way home planned, a recorded run's file. The host's
tick must not wait on them (coal holds the GIL through each query: on a thread of the server the plant ran at 0.68 of its idle speed
while a way out was walked). One worker per motion space (`Walks`: its own Safety and collider), shared by every session of the
process, at the default QoS class: someone always waits on a way out while the machine only holds still (at utility, an overloaded
felix crawled for minutes). A command waiting on a call (a Go, a script's start: host/served/realmove.py, realscripts.py) is said in
the frames as `certifying` (`Watch`); one stuck past GRACE after it was cancelled has its child restarted (host/base/worker.py).
"""

from __future__ import annotations

import atexit
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol


from host.base.worker import DEFAULT, CallFuture, Worker

if TYPE_CHECKING:
    pass

GRACE = 5.0  # s a cancelled walk gets to stop at its next sample before its worker is restarted


class Call(Protocol):
    """The call a worker runs (host/base/worker.py _Call): its cancel flag and its progress hearer."""

    def cancelled(self) -> bool: ...

    def progress(self, stage: str, fraction: float) -> None: ...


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



_workers: dict[str, Worker] = {}  # per motion space: the process's sessions share it (a rebuild keeps it)


def worker(signature: str) -> Worker:
    if signature not in _workers:
        for old in _workers.values():  # npm run space since: the old space's is moot
            old.close()
        _workers.clear()
        _workers[signature] = Worker("host.served.certjobs:Walks", signature, qos=DEFAULT)
    return _workers[signature]


def _close() -> None:
    for w in _workers.values():
        w.close()
    _workers.clear()


atexit.register(_close)
