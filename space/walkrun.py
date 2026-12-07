"""A trajectory's samples asked of the FAST wall on several processes, with the verdict the one-process walk gives.

What it replaces: `for pose in poses: Space.check(pose, FAST)` (host/safety/admission.py script) — the first pose the wall stops is the
trajectory's `bad`. The poses are independent questions with one exception: the IK is tracked (space/tracked_platform.py Platform.solve
walks from the last solved pose, so a pose's joint vector depends on the one before it), and that is a platform state of two small
arrays (`Platform.save`: qs, last). Nothing else a pose's FAST verdict reads is remembered between queries (space/probe.py: "It reads
nothing remembered"; tests/test_space_history.py). So a run is cut into chunks, each handed its state at its start and asked on a process
of its own, and the answer is the earliest chunk's first stop.

Why it is the one-process answer, exactly (the safety argument; tests/test_walkrun.py holds it):
  1. A chunk's start state is the one the one-process walk has there: the prepass here solves every pose in order on a platform of its
     own (`Platform.solve`, the call `check` makes first), and a pose that passes `check` leaves the platform exactly where `solve` left
     it (space/space.py `_check`: slack's solve_ball restores, a stop restores, a pass keeps). It is the same kernel on the same inputs:
     the same bits.
  2. A chunk replays its poses with `Space.check(pose, FAST)`, the same call the one-process walk makes, from that state: the same
     verdicts for the poses in it, as long as the poses before it pass.
  3. If a pose before the chunk is refused, that pose is in an earlier chunk (or is the pose the prepass cannot solve, `limit`), and the
     earliest stop is taken: a later chunk's verdict, right or not (its start state is then not the one-process walk's), can only name
     a later pose, so it never changes the answer.
  4. So the first refused pose is the one-process walk's, never later and never earlier: no pose it refuses passes here and none it
     passes is refused. A pose the prepass cannot solve is refused by `check` at that pose too (kinematic's first step is the same solve).
A cancel is answered with the index the run had reached (the stop `admission.script` already reports for a cancel).

The pool is core.procpool's (spawn: each child builds its own engine, ~4 s, once; it dies with its parent). coal and the Python glue
hold the GIL, so threads would not scale (the kernels are nogil, the glue between them is not): hence processes, as for every parallel
walk (space/runtime.py).
"""

from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, wait
from concurrent.futures.process import BrokenProcessPool
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

from core import procpool

if TYPE_CHECKING:
    from concurrent.futures import ProcessPoolExecutor

    from space.runtime import Space
    from space.tracked_platform import Platform

CHUNK = 128  # poses a task carries: ~0.1 s of a child's work, so a refusal leaves little wasted and a task's pickling is nothing
INFLIGHT = 2  # tasks queued per child: a child is never idle between tasks, and an early stop wastes at most this many chunks each
MIN_POSES = 1500  # fewer poses than this (~1 s of one process) are walked in the caller: the pool's hand-off would not pay
IDLE_S = 300.0  # s the children are kept after a walk: a compile, then its start, then the next compile
POLL = 0.02  # s between the caller's looks at its cancel while the children work
MAX_PROCS = 4  # the default pool (see procs()): a laptop's or a hub machine's performance cores, the rest left to the live twin


def procs() -> int:
    """Children a walk pool has (0: none, the caller walks): SP2_WALK_PROCS, else half the cores up to MAX_PROCS (they are CPU-bound, and
    the efficiency cores the other half is only slower ones). ValueError for anything but a non-negative integer."""
    v = os.environ.get("SP2_WALK_PROCS", "")
    if not v:
        return min(MAX_PROCS, (os.cpu_count() or 1) // 2)
    if not (v.isascii() and v.isdigit()):
        raise ValueError(f"SP2_WALK_PROCS={v!r}: want a non-negative integer (0: walk in the caller)")
    return int(v)


_child: Space | None = None  # the pool child's own Space (built by _start)


def _start(signature: str) -> None:
    """A child's engine: its own SpaceState on the parent's motion space (a mismatch refuses, as Safety does), the FAST check's kernels
    loaded from their cache by one query in and one outside the space (space/probe.py)."""
    global _child
    from space.runtime import Space
    from space.scene import home_pose
    from space.space import FAST

    _child = s = Space()
    if s.srv.signature != signature:
        raise RuntimeError(f"motion space {s.srv.signature} is not the parent's {signature}: npm run space")
    home = home_pose()
    for at in (home, home - [0, 0, 50, 0, 0, 0]):
        s.reset()
        s.check(at, FAST)
    s.reset()


def _ping() -> bool:
    return _child is not None


def _run(first: int, poses: NDArray[np.float64], state: tuple[NDArray[np.float64], NDArray[np.float64]]) -> tuple[int, int | None]:
    """A child's task: the poses (from index `first`) checked from the platform `state`, in order -> (first, the index of the first one
    refused or None)."""
    from space.space import FAST

    assert _child is not None
    hit = _child.first_stop(poses, FAST, state)
    return first, None if hit is None else first + hit


class _Walk:
    """One run's bookkeeping, on the caller's side: the prepass that hands each chunk its state, the tasks in flight, the answers in."""

    def __init__(self, pool: WalkPool, rows: NDArray[np.float64], platform: Platform):
        self.pool, self.rows, self.pre = pool, rows, platform
        self.n = len(rows)
        self.starts = list(range(0, self.n, CHUNK))
        self.tasks: dict[Future[tuple[int, int | None]], int] = {}  # in flight: the chunk's start
        self.found: dict[int, int | None] = {}  # chunk start -> its first stop, once answered
        self.limit = self.n  # the first pose the prepass cannot solve (a stop, by `check`'s first step), else n
        self.prepassed, self.next, self.head = 0, 0, 0  # poses solved; the next chunk to hand out; the first chunk not yet judged

    def hand_out(self) -> None:
        """Hand chunks to the children while there is room: each with the platform state at its start."""
        ex = self.pool.executor()
        while self.next < len(self.starts) and self.starts[self.next] < self.limit and len(self.tasks) < INFLIGHT * self.pool.n:
            a = self.starts[self.next]
            while self.prepassed < a and self.limit == self.n:  # the state at a: every pose before it solved, in order
                if self.pre.solve(self.rows[self.prepassed]).ok:
                    self.prepassed += 1
                else:
                    self.limit = self.prepassed
            if self.limit < self.n:
                return  # no state past a pose that does not solve: the chunks before it are all there is to ask
            self.tasks[ex.submit(_run, a, self.rows[a : a + CHUNK], self.pre.save())] = a
            self.next += 1

    def verdict(self, progress: Callable[[float], None] | None) -> tuple[bool, int | None]:
        """(done, answer): the head of the run judged as far as its chunks are in. A chunk's first stop (or the prepass's limit) ends it."""
        while self.head < len(self.starts):
            a = self.starts[self.head]
            if a >= self.limit:  # every chunk before the pose the prepass cannot solve passed
                break
            if a not in self.found:
                return False, None
            if (hit := self.found.pop(a)) is not None:
                return True, min(hit, self.limit)
            self.head += 1
            if progress is not None:
                progress(min(self.starts[self.head] if self.head < len(self.starts) else self.n, self.limit) / self.n)
        return True, self.limit if self.limit < self.n else None

    def collect(self, done: set[Future[tuple[int, int | None]]]) -> None:
        for f in done:
            a, hit = f.result()
            del self.tasks[f]
            self.found[a] = hit

    def reached(self) -> int:
        return self.starts[self.head]


class WalkPool:
    """A walk's children, for the motion space `signature`: built by the first long walk (~4 s, each child an engine of ~650 MB), ended
    after IDLE_S s without one (`close` ends them at once), so they are held only while routines are being worked on."""

    def __init__(self, signature: str, n: int | None = None):
        self.signature, self.n = signature, procs() if n is None else n
        self._ex: ProcessPoolExecutor | None = None
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    @property
    def usable(self) -> bool:
        return self.n >= 1

    def warm(self) -> None:
        """Start the children building their engines (not waited for): the first walk finds them ready, or waits for the rest."""
        ex = self.executor()
        for _ in range(self.n):
            ex.submit(_ping)

    def executor(self) -> ProcessPoolExecutor:
        with self._lock:
            self._stop_timer()
            if self._ex is None:
                # A certify worker is a daemonic process (host/base/worker.py: its parent ends it), and multiprocessing refuses a daemon its
                # own children. The children here end with their parent (core.procpool die_with_parent), so the flag guards nothing for them.
                mp.current_process()._config["daemon"] = False  # pyright: ignore[reportAttributeAccessIssue]  # a Worker's child: see above
                self._ex = procpool.pool(self.n, _start, (self.signature,))
            return self._ex

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = None

    def close(self) -> None:
        with self._lock:
            self._stop_timer()
            if self._ex is not None:
                self._ex.shutdown(wait=False, cancel_futures=True)
                self._ex = None

    def _idle(self) -> None:
        """A walk ended: the children are ended IDLE_S s on unless another walk comes."""
        with self._lock:
            self._stop_timer()
            self._timer = threading.Timer(IDLE_S, self.close)
            self._timer.daemon = True
            self._timer.start()

    def first_stop(
        self,
        platform_of: Callable[[], Platform],
        poses: ArrayLike,
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[float], None] | None = None,
    ) -> int | None:
        """The index of the first of `poses` (n×6, a walk from zero) the FAST wall stops, as `Space.first_stop` answers it in one process
        (the module doc says why exactly); None: all pass. A cancel returns the index reached. `platform_of()`: a new platform on the same
        space (the prepass's). `progress(fraction)` as the head of the run passes."""
        rows = np.ascontiguousarray(poses, float)
        if not self.usable or len(rows) < MIN_POSES:
            raise ValueError("WalkPool.first_stop: too few poses, or no children: walk in the caller (Space.first_stop)")
        run = _Walk(self, rows, platform_of())
        try:
            while True:
                run.hand_out()
                done, answer = run.verdict(progress)
                if done:
                    return answer
                if cancelled():
                    return run.reached()
                finished, _ = wait(list(run.tasks), timeout=POLL, return_when=FIRST_COMPLETED)
                run.collect(finished)
        except BrokenProcessPool as e:  # a child died (killed, out of memory): the pool is made anew by the next walk
            self.close()
            raise RuntimeError(f"a walk's helper process died: {e}") from e
        finally:
            for f in run.tasks:
                f.cancel()
            self._idle()


def settle(pool: WalkPool, timeout: float = 120.0) -> None:
    """Wait until every child of `pool` is built (tests; the first walk pays it otherwise)."""
    ex = pool.executor()
    end = time.monotonic() + timeout
    for f in [ex.submit(_ping) for _ in range(pool.n)]:
        f.result(max(0.1, end - time.monotonic()))
