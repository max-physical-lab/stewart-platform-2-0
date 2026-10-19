"""A way out of a rest outside the motion space, certified in a process of
its own (host/live.py, host/safety.py, host/worker.py).

A way out walks its line sample by sample on the meshes: 4–16 s on felix
(the first in a region of the space has no probe memory: 16.2 s, 46 reports,
13 checks and the last segment's 5.1 s), longer on a loaded laptop. On the
session's thread that stopped the simulated machine, its frames and every
command behind it (Stop too) for as long; the real host must not do it on its
tick either. In the background (`background`: the live server) the host goes
on ticking (the machine holds where it rests: its setpoint does not move
until the way out is in) and frames go on. The walk runs in a worker process
(`Walks`, its own Safety and collider; one per motion space, shared by every
session of this process and started when the first is built: the server's
prewarm), at the default QoS class. On a thread of the server it held the
GIL through each coal query: the plant, saturated (oscar, k=1), ran at 0.68
and 0.69 of its idle speed while a way out was walked. In the worker: 0.79–0.90
at the default class, 0.85–0.86 at background (efficiency cores only, the walk
8.4 vs 6 s), 0.89–1.00 at utility (3 samples each at most, oscar at load 8).
Utility was chosen for that, but on an overloaded felix (load 30–50, the
plant at 0.23 of real time) a utility walk crawled: the user's Stream sat at
"planning way out… 8 %" for minutes. Someone always waits on a way out while
the machine only holds still, so the walk takes the default class, and LIMIT
bounds it in wall time: past it, it is refused as overloaded (the command
answered, the deferred ones go on), not left pending. Inline (tests,
recordings) the walk runs where it is asked, as before: deterministic, its
wall time not simulated.

One way out at a time. While it is certified (`busy`) the commands that need
the motion space (DEFERRED) wait, in order, and are applied after it; the
others (power: Stop and Release act at once; the world's ball, the timescale)
are applied as they come. A mode command, a script, Stop or Release cancel
it (the walk stops at its next sample; its last query runs out). When it is
in, `commit` runs on the session thread, unless the machine changed meanwhile
(`guard`): rebuilt, power lost or cycled, the host's mode or setpoint not
the ones it was certified from; then it is refused like any command.
"""

from __future__ import annotations

import atexit
from concurrent.futures import Future
from dataclasses import dataclass, field

import numpy as np

import time

from .worker import DEFAULT, Worker

# what needs the motion space (host/live.py _apply): waits while a way out is certified
DEFERRED = {"move", "script", "mode", "stream"}
CANCELS = {"mode", "script", "stopScript"}  # a new intent: the way out pending is moot (and Stop, Release)
LIMIT = 60.0  # s of wall time a way out may walk while the session runs (felix unloaded: 4–19 s)
GRACE = 5.0  # s an expired walk gets to stop at its next sample before its worker is restarted


@dataclass
class Job:
    future: Future
    commit: object  # (waypoints) -> None, on the session thread once the way out is in
    page: object
    re: str
    about: dict  # what the frames say is being certified (host/report.py `certifying`)
    guard: tuple
    why: str | None = None  # cancelled: why
    at: dict = field(default_factory=dict)  # the walk's progress {stage, percent} (the reader writes it whole)
    worker: object = None  # until the walk starts, what it waits for (host/worker.py waiting)
    spent: float = 0.0  # wall s it has walked while the session ran (a paused one parks: not counted)
    last: float = field(default_factory=time.monotonic)

    def progress(self, stage: str, fraction: float) -> None:
        self.at = {"stage": stage, "percent": round(100 * min(max(fraction, 0.0), 1.0))}

    def state(self) -> dict:
        waits = self.worker.waiting(self.future) if self.worker is not None and not self.at else None
        return {**self.about, **({"stage": waits} if waits else self.at)}


class Walks:
    """The worker's state (host/worker.py): its own Safety for the space `signature`."""

    def __init__(self, signature: str):
        from .safety import Safety  # in the worker only: its collider, its kernels compiled
        self.safety = Safety(signature, walks=True)

    def move(self, call, start, target) -> list:
        return self.safety.move(np.asarray(start, float), np.asarray(target, float), call.cancelled, call.progress)


_workers: dict[str, Worker] = {}  # per motion space: the process's sessions share it (a rebuild keeps it)


def worker(signature: str) -> Worker:
    if signature not in _workers:
        for old in _workers.values():  # npm run space since: the old space's is moot
            old.close()
        _workers.clear()
        _workers[signature] = Worker("host.certify:Walks", signature, qos=DEFAULT)
    return _workers[signature]


@atexit.register
def _close() -> None:
    for w in _workers.values():
        w.close()
    _workers.clear()


class Certifier:
    def __init__(self, background: bool, gate=None):
        self.background, self.gate = background, gate
        self.worker: Worker | None = None
        self.job: Job | None = None
        self.expired: tuple | None = None  # (future, restart after): a walk past LIMIT, cancelled, not stopped yet
        if gate is not None:  # the session parked (host/gate.py): its walk parks at its next sample
            gate.listeners.append(self._follow)

    def _follow(self, open: bool) -> None:
        if self.worker is not None:
            (self.worker.gate.set if open else self.worker.gate.clear)()
        if open and self.job is not None:  # parked meanwhile (the session polls nothing then): not counted
            self.job.last = time.monotonic()

    @property
    def busy(self) -> bool:
        return self.job is not None

    def prepare(self, signature: str) -> None:
        """The worker for the plant's space, started now (it builds while the session does)."""
        if self.background:
            self.worker = worker(signature)
            self._follow(self.gate is None or self.gate.open)

    def run(self, live, page, re: str, about: dict, start, target, commit) -> None:
        """The way from `start` to `target` walked on the worker; commit(waypoints) when it is in."""
        job = Job(None, commit, page, re, about, guard(live), worker=self.worker)
        job.future = self.worker.call("move", np.asarray(start, float), np.asarray(target, float),
                                      progress=job.progress)
        self.job = job

    def cancel(self, why: str) -> None:
        if self.job is not None and self.job.why is None:
            self.job.why = why
            self.worker.cancel(self.job.future)

    def poll(self, live) -> None:
        """On the session thread: a way out that is in is committed (or refused: to its page)."""
        job, now = self.job, time.monotonic()
        if self.expired is not None:
            f, until = self.expired
            if f.done() or self.worker.running != f.id:
                self.expired = None
            elif now > until:  # stuck in one query: the child is ended (its next call builds a new one)
                self.worker.restart()
                self.expired = None
        if job is None:
            return
        if self.gate is None or self.gate.open:
            job.spent += now - job.last
        job.last = now
        if not job.future.done():
            if job.spent <= LIMIT:
                return
            self.cancel(f"it took over {LIMIT:.0f} s of wall time ({job.state().get('stage', 'starting')}): "
                        "the host is overloaded")  # the worker drops it at its next sample
            self.expired = (job.future, now + GRACE)  # else, stuck, its child is ended then
        self.job = None
        try:
            if job.why is not None:
                raise ValueError(f"cancelled: {job.why}")
            points = job.future.result()
            changed = _changed(job.guard, guard(live))
            if changed:
                raise ValueError(f"the machine changed while the way out was certified ({changed}): try again")
            job.commit(points)
        except (ValueError, KeyError, TypeError) as e:
            live.emit({"type": "refused", "to": job.page, "re": job.re, "message": f"{e}"})
        except Exception as e:  # noqa: BLE001 — refused, reported; the session goes on
            live.emit({"type": "refused", "to": job.page, "re": job.re,
                       "message": f"failed: {type(e).__name__}: {e}"})

    def wait(self, live) -> None:
        """Until the pending way out is in and committed (tests)."""
        if self.job is not None:
            self.job.future.exception()
            self.poll(live)

    def close(self) -> None:
        self.cancel("the session stopped")  # the worker stays: the next session's (closed at exit)


def guard(live) -> tuple:
    h = live.host
    return h, live.mode, h.mode, h.power, h.resynced, h.setpoint.copy()


def _changed(was: tuple, now: tuple) -> str | None:
    names = ("rebuilt", "another mode", "another mode", "power", "power cycled", "moved")
    for name, a, b in zip(names, was, now):
        same = np.array_equal(a, b) if isinstance(a, np.ndarray) else a is b or a == b
        if not same:
            return name
    return None


def commands(live) -> None:
    """Every queued command, in order, those needing the motion space after a pending way out
    (live.later keeps them); answers to their pages (host/live.py _apply)."""
    c = live.certifier
    c.poll(live)
    while live.later and not c.busy:
        live._run_command(*live.later.popleft())
    while not live.inbox.empty():
        page, msg = live.inbox.get()
        kind = msg.get("type") if isinstance(msg, dict) else None
        if kind in CANCELS or kind == "power" and msg.get("action") in ("stop", "release"):
            c.cancel(f"{kind} {msg.get('mode') or msg.get('action') or ''}".strip())
        if (c.busy or live.later) and (kind in DEFERRED or kind == "sim" and msg.get("action") in ("reset", "kind")):
            if kind == "stream" and live.later and live.later[-1][1].get("type") == "stream":
                live.later.pop()  # a slider at 60 Hz behind a way out: only its latest target matters
            live.later.append((page, msg))
            continue
        live._run_command(page, msg)
