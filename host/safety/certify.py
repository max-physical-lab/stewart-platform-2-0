"""A way out of a rest outside the motion space, certified in a process of
its own (host/live.py, host/safety/guard.py, host/worker.py).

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
the machine only holds still, so the walk takes the default class, and WAY_OUT_S
bounds it in wall time: past it, it is refused as overloaded (the command
answered, the deferred ones go on), not left pending. A refusal goes to every
page: the mode (or the Go) it was for is every page's. Inline (tests,
recordings) the walk runs where it is asked, as before: deterministic, its
wall time not simulated.

One way out at a time. While it is certified (`busy`) the commands that need
the motion space (DEFERRED) wait, in order, and are applied after it; the
others (power: Stop and Release act at once; the world's ball, the timescale)
are applied as they come. A mode command, a script, Stop or Release cancel
it: dropped at once (refused, the commands behind it applied in the same
pass), its walk left to stop at its next sample (its last query runs out; a
new walk queues behind it, the frames say so, and one stuck past GRACE has
its child restarted: host/worker.py). A mode command for the mode already
being certified is not a new intent: it waits behind it. When it is
in, `commit` runs on the session thread, unless the machine changed meanwhile
(`guard`): rebuilt, power lost or cycled, the host's mode or setpoint not
the ones it was certified from; then it is refused like any command.
"""

from __future__ import annotations

import atexit
import time
import warnings
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from ..policy import DRIVES, refusal
from ..worker import DEFAULT, CallFuture, Worker

# what needs the motion space (host/live.py _apply): waits while a way out is certified
DEFERRED = {"move", "script", "mode", "stream"}
CANCELS = {"mode", "script", "stopScript"}  # a new intent: the way out pending is moot (and Stop, Release)
WAY_OUT_S = 60.0  # s of wall time a way out may walk while the session runs (felix unloaded: 4–19 s)
GRACE = 5.0  # s an expired walk gets to stop at its next sample before its worker is restarted


@dataclass
class Job:
    future: CallFuture = field(init=False)  # the walk's call (Certifier.run sets it)
    commit: Callable[[list], None]  # (waypoints), on the session thread once the way out is in
    re: str
    about: dict  # what the frames say is being certified (host/report.py `certifying`)
    guard: tuple
    why: str | None = None  # cancelled: why
    at: dict = field(default_factory=dict)  # the walk's progress {stage, percent} (the reader writes it whole)
    worker: Worker | None = None  # until the walk starts, what it waits for (host/worker.py waiting)
    spent: float = 0.0  # wall s it has walked while the session ran (a paused one parks: not counted)
    last: float = field(default_factory=time.monotonic)
    undo: Callable[[], None] | None = None  # what the command changed ahead of the way out, put back if refused

    def progress(self, stage: str, fraction: float) -> None:
        self.at = at(stage, fraction)

    def state(self) -> dict:
        return told(self.about, self.at, self.worker, self.future)


def at(stage: str, fraction: float) -> dict:
    """A walk's progress as the frames say it: {stage, percent}."""
    return {"stage": stage, "percent": round(100 * min(max(fraction, 0.0), 1.0))}


def told(about: dict, at_: dict, worker: Worker | None, future: CallFuture | None) -> dict:
    """The frames' `certifying`: what is certified, and its stage: the walk's own, or until it reports one, why it has not started."""
    waits = worker.waiting(future) if worker is not None and future is not None and not at_ else None
    return {**about, **({"stage": waits} if waits else at_)}


@dataclass
class Watch:
    """A worker call a command waits for (host/served/realmove.py: a Go certified and planned), said in the frames as a Job's is (`certifying`,
    host/served/realframe.py): host/served/realscripts.py `_ask` sets its future and hands the call's progress to it (the reader thread writes `at` whole)."""
    about: dict
    worker: Worker
    future: CallFuture | None = None
    at: dict = field(default_factory=dict)

    def progress(self, stage: str, fraction: float) -> None:
        self.at = at(stage, fraction)

    def state(self) -> dict:
        return told(self.about, self.at, self.worker, self.future)


class Walks:
    """The worker's state (host/worker.py): its own Safety for the space `signature`."""

    def __init__(self, signature: str):
        from space.runtime import Space  # in the worker only
        from .nominal import nominal

        from .guard import Safety  # in the worker only: its collider, its kernels compiled
        self.safety = Safety(signature, walks=True)
        self.probe = Space(self.safety.srv)  # `inside`'s platform: the walks' stay where they are
        try:
            nominal(self.probe, self.safety.refuge)  # its queries compiled here, not in the first response's check
        except Exception as e:  # a warm-up only: the walks go on, `inside` compiles on its first call
            warnings.warn(f"certify: inside() warm-up failed ({type(e).__name__}: {e})", stacklevel=2)
        from ..dynamics import model_for
        from ..served.realtwin import rig_of
        try:
            model_for(rig_of())  # the plans' drive model (compiled once: 1.4 s on felix), built with the worker, not in the first Go
        except Exception as e:  # a warm-up only: plan_home builds it (and says why it cannot) when asked
            warnings.warn(f"certify: planner warm-up failed ({type(e).__name__}: {e})", stacklevel=2)

    def inside(self, call, pose) -> bool:
        from .nominal import nominal  # `pose` inside the motion space as it is: what a disturbance's response asks
        return nominal(self.probe, pose)

    def script_check(self, call, name: str, params: dict, home, rate: float) -> dict:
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
        return {"bad": None, **scriptgen.speed(script, home, rate, params.get("vmax"))}

    def plan_home(self, call, start, home, rate: float, speed: float = 0.5):
        from ..served.realsession import home_plan, rig_of  # the certified, planned way home (host/served/realsession.py), a small picklable plan
        return home_plan(self.safety, rig_of(), rate, start, home, speed, call.cancelled, call.progress)

    def save_run(self, call, run, trim, name: str, label: str, meta: dict, out: str, sent: list | None = None, tapes: str | None = None) -> dict:
        from ..served import realrecord  # a recorded run's file, made here (host/served/realrecord.py make), in the session's folders
        return realrecord.make(run, trim, name, label, meta, out, sent, tapes)

    def move(self, call, start, target, enter: bool = False) -> list:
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
        self.expired: list[tuple[CallFuture, float]] = []  # (future, restart after): walks cancelled, not stopped yet
        self.dropped: list = []  # cancelled jobs, their refusals not said yet (poll)
        if gate is not None:  # the session parked (hwc.serve.gate): its walk parks at its next sample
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

    def run(self, live, re: str, about: dict, start, target, commit, enter: bool = False) -> None:
        """The way from `start` to `target` walked on the worker (`enter`: only into the space,
        host/safety/guard.py move); commit(waypoints) when it is in."""
        assert self.worker is not None  # prepare() started it
        job = Job(commit, re, about, guard(live), worker=self.worker)
        job.future = self.worker.call("move", np.asarray(start, float), np.asarray(target, float), enter,
                                      progress=job.progress)
        self.job = job

    def cancel(self, why: str) -> None:
        """The pending way out dropped now (refused at the next poll); its walk stops at its next
        sample, else its child is restarted past GRACE (poll)."""
        job, self.job = self.job, None
        if job is None:
            return
        job.why = why
        assert self.worker is not None  # a job exists only on a started worker
        self.worker.cancel(job.future)
        self.dropped.append(job)
        if not job.future.done():
            self.expired.append((job.future, time.monotonic() + GRACE))

    def poll(self, live) -> None:
        """On the session thread: a way out that is in is committed (or refused: to its page)."""
        job, now = self.job, time.monotonic()
        self.expired = [(f, until) for f, until in self.expired if not f.done()]  # one not started is skipped
        for f, until in self.expired:
            assert self.worker is not None  # a walk expires only on a started worker
            if now > until and self.worker.running == f.id:  # stuck in one query: its child ended
                self.worker.restart()  # (the calls behind it go to the new one)
        if job is not None:
            if self.gate is None or self.gate.open:
                job.spent += now - job.last
            job.last = now
            if job.future.done():
                self.job = None
                try:
                    points = job.future.result()
                    changed = _changed(job.guard, guard(live))
                    if changed:
                        raise ValueError(f"the machine changed while the way out was certified ({changed}): try again")
                    job.commit(points)
                except (ValueError, KeyError, TypeError) as e:
                    _refuse(live, job, f"{e}")
                except Exception as e:  # refused, reported; the session goes on
                    _refuse(live, job, f"failed: {type(e).__name__}: {e}")
            elif job.spent > WAY_OUT_S:  # dropped: the worker stops it at its next sample (else GRACE)
                self.cancel(f"it took over {WAY_OUT_S:.0f} s of wall time ({job.state().get('stage', 'starting')}): "
                            "the host is overloaded")
        for job in self.dropped:
            _refuse(live, job, f"cancelled: {job.why}")
        self.dropped.clear()

    def wait(self, live) -> None:
        """Until the pending way out is in and committed (tests)."""
        if self.job is not None:
            self.job.future.exception()
        self.poll(live)

    def close(self) -> None:
        self.cancel("the session stopped")  # the worker stays: the next session's (closed at exit)


def _refuse(live, job: Job, message: str) -> None:
    """To every page: the mode or Go it was for is every page's."""
    if job.undo is not None:
        job.undo()
    live.emit({"type": "refused", "re": job.re, "message": message})


def guard(live) -> tuple:
    h = live.host
    return h, live.mode, h.mode, h.power, h.resynced, h.setpoint.copy()


def _changed(was: tuple, now: tuple) -> str | None:
    names = ("rebuilt", "another mode", "another mode", "power", "power cycled", "moved")
    for name, a, b in zip(names, was, now, strict=True):
        same = np.array_equal(a, b) if isinstance(a, np.ndarray) else a is b or a == b
        if not same:
            return name
    return None


def commands(live) -> None:
    """Every queued command, in order, those needing the motion space after a pending way out
    (live.later keeps them); answers to their pages (host/live.py _apply)."""
    c = live.certifier
    c.poll(live)
    _flush(live)
    while not live.inbox.empty():
        page, msg = live.inbox.get()
        kind = msg.get("type") if isinstance(msg, dict) else None
        same = kind == "mode" and c.busy and c.job.about.get("mode") == msg.get("mode")  # not a new intent
        if kind == "power" and msg.get("action") in ("stop", "release"):
            _moot(live, msg["action"])  # what waited for the way out must not act before it either
        if not same and (kind in CANCELS or kind == "power" and msg.get("action") in ("stop", "release")):
            c.cancel(f"{kind} {msg.get('mode') or msg.get('action') or ''}".strip())
            c.poll(live)  # its refusal first, then what waited behind it, then this command
            _flush(live)
        if (c.busy or live.later) and (kind in DEFERRED or kind == "sim" and msg.get("action") in ("reset", "kind")):
            if kind == "stream" and live.later and live.later[-1][1].get("type") == "stream":
                live.later.pop()  # a slider at 60 Hz behind a way out: only its latest target matters
            live.later.append((page, msg))
            continue
        live._run_command(page, msg)


def _moot(live, act: str) -> None:
    """A Stop or Release: the driving commands waiting in live.later are dropped and their pages
    told, as those still in the inbox were (hwc.serve.inbox put); the world's keep their turn."""
    keep = deque()
    for page, msg in live.later:
        if msg.get("type") in DRIVES:
            live._out(refusal(msg, f"dropped: a {act.title()} came after it", page))
        else:
            keep.append((page, msg))
    live.later = keep


def _flush(live) -> None:
    """The commands that waited for the way out, in order, until one starts another."""
    while live.later and not live.certifier.busy:
        live._run_command(*live.later.popleft())
