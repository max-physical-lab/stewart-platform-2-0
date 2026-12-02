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
import threading
from dataclasses import dataclass, field
from typing import Protocol

from host.base.worker import DEFAULT, CallFuture, Worker

GRACE = 5.0  # s a cancelled walk gets to stop at its next sample before its worker is restarted


class Call(Protocol):
    """The call a worker runs (host/base/worker.py _Call): its cancel flag and its progress hearer."""

    def cancelled(self) -> bool: ...

    def progress(self, stage: str, fraction: float | None) -> None: ...


def at(stage: str, fraction: float) -> tuple[str, int]:
    """A walk's progress as the frames say it: (stage, percent)."""
    return stage, round(100 * min(max(fraction, 0.0), 1.0))


@dataclass
class Watch:
    """A certification a command waits for, said in the frames (`certifying`, host/served/realframe.py). `about` is what is certified:
    {kind: move|script|record|balance, name, …} plus the keys the page reads (a move's `move` and `mode`, a balance's `mode`). A certification
    is one worker call: `attach` starts a new one (its percent starts again; `stage` is the worker's own name for what it does, or why it has
    not started), and within one call the percent never goes back (a stage that restarts at 0 holds the percent it reached). `cancel` is a Stop:
    the call is cancelled at its next sample (the worker's own cancel), and `stopped` tells the command (host/served/realscripts.py `_ask`)
    that nothing it was certifying is to be installed."""
    about: dict[str, object]
    worker: Worker
    future: CallFuture | None = None
    at: dict[str, object] = field(default_factory=dict)  # the current call's stage and percent (what the frames say)
    stopped: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _gen: int = 0  # the current worker call (`begin`)
    _peak: int | None = None  # the current call's largest percent

    def begin(self) -> int:
        """A new worker call starts: its percent starts again. -> its generation: its progress is told with it (`progress`), so a word from
        the call before, still on its way, is not this call's."""
        with self._lock:
            self._gen += 1
            self.future, self.at, self._peak = None, {}, None
            return self._gen

    def attach(self, f: CallFuture) -> None:
        """The worker call now being certified (`begin` came first); a Stop that came before it cancels it at once."""
        with self._lock:
            self.future = f
            if self.stopped:
                self.worker.cancel(f)

    def progress(self, stage: str, fraction: float | None, gen: int | None = None) -> None:
        """A stage's word: `fraction` None is a stage that is not measured (its name only, no percent). Within one call the percent never goes back."""
        with self._lock:
            if gen is not None and gen != self._gen:
                return
            if fraction is None:
                self.at = {"stage": stage}
                return
            name, pct = at(stage, fraction)
            self._peak = pct if self._peak is None else max(pct, self._peak)
            self.at = {"stage": name, "percent": self._peak}

    def cancel(self) -> None:
        """A Stop: the certification's call is cancelled (checked by the walk between samples); what it returns is not installed."""
        with self._lock:
            self.stopped = True
            if self.future is not None and not self.future.done():
                self.worker.cancel(self.future)

    def state(self) -> dict[str, object]:
        """What is certified, and its stage: the walk's own, or until it reports one, why it has not started."""
        with self._lock:
            future, at = self.future, dict(self.at)
        waits = self.worker.waiting(future) if future is not None and not at else None
        return {**self.about, **({"stage": waits} if waits else at)}


_workers: dict[str, Worker] = {}  # per motion space: the process's sessions share it (a rebuild keeps it)
_lock = threading.Lock()  # the warm-up thread and a command may ask at once: one check-and-make, one child per space


def worker(signature: str) -> Worker:
    with _lock:
        if signature not in _workers:
            for old in _workers.values():  # npm run space since: the old space's is moot
                old.close()
            _workers.clear()
            _workers[signature] = Worker("host.served.certjobs:Walks", signature, qos=DEFAULT)
        return _workers[signature]


def _close() -> None:
    with _lock:
        for w in _workers.values():
            w.close()
        _workers.clear()


atexit.register(_close)
