"""A way out of a rest outside the motion space, certified off the session's
thread (host/live.py, host/safety.py).

A way out walks its line sample by sample on the meshes: 4–16 s on felix
(the first in a region of the space has no probe memory: 16.2 s, 46 reports,
13 checks and the last segment's 5.1 s), longer on a loaded laptop. On the
session's thread that stopped the simulated machine, its frames and every
command behind it (Stop too) for as long; the real host must not do it on its
tick either. In the background (`background`: the live server) the host goes
on ticking (the machine holds where it rests: its setpoint does not move
until the way out is in), frames go on, and while the plant shares the GIL
with the walk it runs at ~40 % of its speed (0.285 vs 0.679 sim s per wall s
on felix, measured). Inline (tests, recordings) the walk runs where it is
asked, as before: deterministic, its wall time not simulated.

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

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

# what needs the motion space (host/live.py _apply): waits while a way out is certified
DEFERRED = {"move", "script", "mode", "stream"}
CANCELS = {"mode", "script", "stopScript"}  # a new intent: the way out pending is moot (and Stop, Release)


@dataclass
class Job:
    future: Future
    commit: object  # (waypoints) -> None, on the session thread once the way out is in
    page: object
    re: str
    about: dict  # what the frames say is being certified (host/report.py `certifying`)
    guard: tuple
    cancel: threading.Event = field(default_factory=threading.Event)
    why: str | None = None  # cancelled: why
    at: dict = field(default_factory=dict)  # the walk's progress {stage, percent} (the worker writes it whole)

    def progress(self, stage: str, fraction: float) -> None:
        self.at = {"stage": stage, "percent": round(100 * min(max(fraction, 0.0), 1.0))}

    def state(self) -> dict:
        return {**self.about, **self.at}


class Certifier:
    def __init__(self, background: bool):
        self.background = background
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="certify") if background else None
        self.job: Job | None = None

    @property
    def busy(self) -> bool:
        return self.job is not None

    def run(self, live, page, re: str, about: dict, walk, commit) -> None:
        """walk(cancelled, progress) certifies (its waypoints; ValueError if refused); commit(them)
        acts on it. Inline: both now. Background: the walk on the worker, commit when it is in."""
        if not self.background:
            commit(walk(lambda: False, None))
            return
        job = Job(None, commit, page, re, about, guard(live))
        job.future = self.pool.submit(walk, job.cancel.is_set, job.progress)
        self.job = job

    def cancel(self, why: str) -> None:
        if self.job is not None and self.job.why is None:
            self.job.why = why
            self.job.cancel.set()

    def poll(self, live) -> None:
        """On the session thread: a way out that is in is committed (or refused: to its page)."""
        job = self.job
        if job is None or not job.future.done():
            return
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
        self.cancel("the session stopped")
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)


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
            live.later.append((page, msg))
            continue
        live._run_command(page, msg)
