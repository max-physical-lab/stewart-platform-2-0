"""The motion space's slow questions on a thread of this process: a way out of a rest outside the space walked on the meshes (4–16 s on felix,
longer on a loaded laptop), a script's check, the way home planned, a recorded run's file. One Planner per motion space, shared by every session
of the process; its state (host/served/certjobs.py Walks: its own Safety, the planner's drive model warm) is built on its thread, off the session's,
and calls are served one at a time, in order, at the default QoS class (host/base/lowthread.py): someone always waits on a way out while the machine
only holds still, and the live threads keep their share on a loaded machine.

The kernels the walks run hold no GIL (space/nbjit.py), and the walks' Space is a lane of the process's one collider (space/runtime.py): a walk
costs the hub its Python glue's time, not a process with a collider of its own (~650 MB), and what it asks never waits on the stream's wall.

    p = Planner("host.served.certjobs:Walks", signature)
    f = p.call("move", start, target, progress=lambda stage, fraction: ...)
    f.result()       # concurrent.futures.Future: the method's return, or its ValueError (a refusal), or RuntimeError (anything else)
    p.cancel(f)      # the call's `cancelled()` turns true (checked between samples); calls queued before it are skipped
    p.close()

`CallFuture.answer(quiet_s)` waits while the call keeps talking (a stuck one is silent for quiet_s). A thread cannot be killed: `restart` abandons
a call stuck past its cancel (that call fails: "the worker stopped") and the calls queued behind it go to a new thread and a new state, in order;
the stuck thread ends when its call returns, its answer dropped. A state that fails to build answers the first call with why and the next call
builds anew. Until a call starts, `waiting(f)` says what it waits for: the build, or the call before it (a call cancelled before it starts is
skipped, except a method its state lists in `uncancellable`).
"""

from __future__ import annotations

import importlib
import itertools
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from typing import Any

from host.base import lowthread
from host.base.worker import NOT_STARTED, CallFuture, KeepsCalls

JOIN_S = 5.0  # s a close waits for the thread (a call in its middle ends at its next sample: close cancels every call)


class _Job:
    def __init__(self, future: CallFuture, name: str, args: tuple[Any, ...], progress: Callable[..., Any] | None):
        self.future = future
        self.name = name
        self.args = args
        self.progress = progress


class _Call:
    """What a method of the state is handed: its cancel flag and its progress hearer."""

    def __init__(self, planner: Planner, job: _Job):
        self.planner, self.job, self.last = planner, job, None

    def cancelled(self) -> bool:
        return self.planner.cancel_mark >= self.job.future.id

    def progress(self, stage: str, fraction: float | None) -> None:
        now = (stage, None if fraction is None else round(100 * fraction))  # (an unmeasured stage: its name only, once)
        if now != self.last:  # a few dozen a call, not one a sample
            self.last = now
            self.job.future.heard = time.monotonic()
            if self.job.progress is not None:
                self.job.progress(stage, fraction)


class Planner:
    ready: bool  # the state is built

    def __init__(self, factory: str, *args: Any):
        self.factory, self.args = factory, args
        self.cond = threading.Condition()
        self.ids = itertools.count(1)
        self.queue: deque[_Job] = deque()
        self.cancel_mark = 0  # the id of the call cancelled last: every call at or below it is cancelled
        self.current: _Job | None = None  # the call it runs
        self.ready, self.closed, self.gen = False, False, 0
        self.thread: threading.Thread | None = None
        self._start()

    @property
    def running(self) -> int | None:
        """The id of the call it runs (None: none)."""
        job = self.current
        return None if job is None else job.future.id

    def waiting(self, f: CallFuture) -> str | None:
        """Why call `f` has not started (None: it has, or is done)."""
        if f.done() or self.running == f.id:
            return None
        if not self.ready:
            return "the planner is building (its collider lane, the space's kernels)"
        return "after the call before it" if self.running is not None else "queued"

    def _start(self) -> None:
        """A thread that builds the state and serves the queue (under the condition's lock, or from the constructor)."""
        self.gen += 1
        gen = self.gen
        self.ready = False
        self.thread = lowthread.start(lambda: self._serve(gen), f"planner {self.factory}")

    def call(self, name: str, *args: Any, progress: Callable[..., Any] | None = None) -> CallFuture:
        f = CallFuture()
        with self.cond:
            if self.closed:
                f.set_exception(RuntimeError("the worker is closed"))
                return f
            if (
                self.thread is None or not self.thread.is_alive()
            ):  # its build failed (the call before it was told): this one builds anew
                self._start()
            f.id = next(self.ids)
            self.queue.append(_Job(f, name, args, progress))
            self.cond.notify_all()
        return f

    def cancel(self, f: CallFuture) -> None:
        with self.cond:
            self.cancel_mark = max(self.cancel_mark, f.id)

    def restart(self) -> None:
        """Abandon the call that is stuck (it fails: "the worker stopped"); the calls queued behind it go to a new thread, in order."""
        with self.cond:
            if self.closed:
                raise RuntimeError("the worker is closed")
            stuck, self.current = self.current, None
            self._start()
            self.cond.notify_all()
        if stuck is not None and not stuck.future.done():
            stuck.future.set_exception(RuntimeError("the worker stopped"))

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cancel_mark = 2**62
            self.cond.notify_all()
            thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(JOIN_S)
        with self.cond:
            gone = list(self.queue)
            self.queue.clear()
        for j in gone:
            if not j.future.done():
                j.future.set_exception(RuntimeError("the worker is closed"))

    def _take(self, gen: int) -> _Job | None:
        """The next call (None: this thread is done: closed, or a restart made a new one)."""
        with self.cond:
            while not self.queue and not self.closed and gen == self.gen:
                self.cond.wait()
            if self.closed or gen != self.gen:
                return None
            return self.queue.popleft()

    def _serve(self, gen: int) -> None:
        module, name = self.factory.split(":")
        try:
            state = getattr(importlib.import_module(module), name)(*self.args)  # at the default class: someone may wait
        except Exception:  # noqa: BLE001 the first call is told why there is no state; the next builds anew
            why = traceback.format_exc(limit=3)
            job = self._take(gen)
            if job is not None:
                job.future.set_exception(RuntimeError(f"the worker did not start: {why}"))
            return
        keep: frozenset[str] = state.uncancellable if isinstance(state, KeepsCalls) else frozenset()
        with self.cond:
            if gen == self.gen:
                self.ready = True
        while (job := self._take(gen)) is not None:
            f = job.future
            if (
                self.cancel_mark >= f.id and job.name not in keep
            ):  # cancelled while it waited: not started (a state names the methods that must not be lost)
                f.set_exception(ValueError(NOT_STARTED))
                continue
            with self.cond:
                self.current = job
            f.heard = time.monotonic()
            try:
                out = getattr(state, job.name)(_Call(self, job), *job.args)
                outcome: tuple[str, Any] = ("ok", out)
            except ValueError as e:
                outcome = ("refused", str(e))
            except Exception as e:  # noqa: BLE001 the call fails, the planner serves on
                outcome = ("failed", f"{type(e).__name__}: {e}")
            with self.cond:
                mine = gen == self.gen
                if mine:
                    self.current = None
            if f.done() or not mine:  # restarted meanwhile: its future was failed, its answer is dropped
                return
            kind, value = outcome
            if kind == "ok":
                f.set_result(value)
            else:
                f.set_exception(ValueError(value) if kind == "refused" else RuntimeError(value))
