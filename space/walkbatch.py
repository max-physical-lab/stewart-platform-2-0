"""A trajectory's samples asked of the FAST wall in blocks, on threads, with the verdict the one-pose walk gives.

What it replaces: `for pose in poses: Space.check(pose, FAST)` (host/safety/admission.py script) — the first pose the wall stops is the
trajectory's `bad`. Of ~4 ms a pose, the compiled kernels (the error ball's IK, the placements' pads, the pair certificates) are ~65 %, the
numpy glue between them the rest, and the glue is what holds the GIL: threads over whole `check`s do not scale. Here the glue runs once per
block of BLOCK poses with a leading pose axis (space/errbatch.py: the pose side; below: the placements) and every kernel loop is one
nogil call over the block (space/walkkern.py), so the threads' time is in the kernels and they scale with the cores. No processes: a
process would carry its own engine (~650 MB); the threads share this one, read-only.

Why it is the one-pose walk's answer, exactly (the safety argument; tests/test_walkbatch.py holds each step):
  1. A pose's FAST verdict is a function of the pose and the tracked IK state (qs, last) alone: the probe reads nothing remembered
     (space/probe.py; tests/test_space_history.py), and `check` leaves a platform where `solve` left it when the pose passes. So if every
     pose before i passes, the state `check` meets at i is the one the prepass here has: it solves the poses in order with the same kernel
     on the same arguments (Platform.solve's ikwalk.walk), so the same bits.
  2. Each pose of a block is judged on that state by the same operations `check` runs, on the same values (errbatch, walkkern): every
     numpy operation here is elementwise, a per-matrix gufunc (matmul, svd, einsum over the last axes) or a column-independent kernel, whose
     per-pose result does not depend on how many poses share the call, and every kernel is the one `check` calls. The pose side's
     intermediates (the ball's states and joints, the swings, ratios, reach residuals, σ, the placements) are bit-equal to the one-pose
     path's on random poses to the workspace's edge (tests/test_walkbatch.py); the σ margin (SIGMA_GUARD) holds even where a LAPACK call
     rounds differently.
  3. A pose the batch does not pass — a stop, or anything it would not answer exactly (a state the walked solve would subdivide, a
     non-finite pad) — is not judged by it: the poses are taken in order and each is asked of `Space.check` itself from its own start state,
     and the first that `check` stops is the answer. A pose the batch passes passes `check` (step 2); so no pose `check` stops is passed
     here, and the answer is never later than the one-pose walk's. A pose the batch flags and `check` passes is passed (never earlier).
  4. A pose the prepass cannot solve is stopped by `check`'s first step (the same solve): that index is the answer if nothing before it is.
  5. A walk's result is checked on the way out: CANARY poses spread over those it passed are asked of `check`; any disagreement means this
     platform's numerics are not the ones step 2 holds on, and the walk is redone by `check` alone (Disagrees).
A cancel is answered with the index the run had reached (the stop `admission.script` already reports for a cancel).

One walk at a time per engine: it runs under the engine's lock (Space.first_stop), the lock every query on an engine takes. No kernel here
is `parallel=True` (numba's threading layer, which on this platform is `workqueue`, is not safe for concurrent parallel regions): the
threads are Python's, each calling nogil serial kernels on arrays of its own, the engine's constants read-only and each block's
Gilbert scratch its own.
"""

from __future__ import annotations

import os
import weakref
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait

import numpy as np
import psutil
from numpy.typing import NDArray

from . import collide, errbatch, ikwalk
from .legkin import MAX_JOINT_STEP
from .space import FAST
from .tracked_platform import Ball, Platform
from .walkkern import PASS, prepass, probe_block

BLOCK = 64  # poses a task carries: ~25 ms of a thread's work, so a refusal wastes little and the numpy glue's call overhead is shared
MIN_POSES = 256  # fewer poses are asked of `check` one by one (the threads' hand-off would not pay)
CANARY = 16  # poses of a walk's answer re-asked of `check` (step 5)
POLL = 0.02  # s between the caller's looks at its cancel while the threads work
INFLIGHT = 2  # blocks queued per thread


class Disagrees(RuntimeError):
    """The batch and `check` answered a pose differently (the module doc, step 5): walk it with `check` alone."""


def threads() -> int:
    """Threads a walk runs: SP2_WALK_THREADS (a positive integer) at most, else the cores; never more than the cores idle now (the live twin's
    hub keeps its cores: threads past the idle ones only time-slice). ValueError for a bad SP2_WALK_THREADS."""
    cores = os.cpu_count() or 1
    v = os.environ.get("SP2_WALK_THREADS", "")
    if v and not (v.isascii() and v.isdigit() and int(v) >= 1):
        raise ValueError(f"SP2_WALK_THREADS={v!r}: want a positive integer")
    cap = int(v) if v else cores
    if v and os.environ.get("SP2_LANE_GRANT"):
        return cap
    return max(1, min(cap, round(cores * (1 - psutil.cpu_percent(0.1) / 100))))


class _Run:
    """One walk's prepass (step 1): the poses solved in order on P's own state in blocks as the threads need them, each pose's joints and plate
    transform recorded (Q, RP, TP), so the state before any pose is known."""

    def __init__(self, P: Platform, rows: NDArray[np.float64]):
        n, self.P, self.rows = len(rows), P, rows
        self.s0 = P.save()
        self.last, self.qs = self.s0[1].copy(), self.s0[0].copy()
        self.Q, self.RP, self.TP = np.empty((n, 6, 6)), np.empty((n, 3, 3)), np.empty((n, 3))
        self.ok, self.jump, self.work = np.empty(6, np.bool_), np.empty(6, np.bool_), ikwalk.scratch(P._depth)
        self.nxt, self.limit = 0, n  # the next pose to hand out; the first pose the prepass cannot solve (n: none)

    def feed(self) -> tuple[int, int]:
        """Solve the next block -> its poses [a, b) (b == a: the pose at a does not solve; the limit)."""
        a = self.nxt
        b = min(a + BLOCK, len(self.rows))
        solved = prepass(
            self.P._args,
            self.rows[a:b],
            self.last,
            self.qs,
            MAX_JOINT_STEP,
            self.P._depth,
            self.Q[a:b],
            self.RP[a:b],
            self.TP[a:b],
            self.ok,
            self.jump,
            self.work,
        )
        if solved < b - a:
            self.limit = b = a + solved
        self.nxt = b
        return a, b

    def before(self, i: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """The platform state `check` meets at pose i when every pose before it passed."""
        return self.s0 if i == 0 else (self.Q[i - 1].copy(), self.rows[i - 1].copy())


class Batch:
    """One per engine (Batch.of): its constants as the compiled loops take them."""

    _of: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    def __init__(self, space):
        self.sp, C = space, space.collider
        self._loaded = False  # the kernels loaded by a block run on the calling thread (_submit)
        pr, D = space.prober, space.prober.drift
        self.P0, self.err = space.platform(), space.err
        key = (True, space.partners)
        pr._among(key)
        m, limits = space.margin, space.limits
        self.limits = (limits._rows, bool(space.partners and limits.extra))
        self.parts = (np.asarray(C.slot, np.int64), D.body[:, 0].astype(np.int64), D.body[:, 1].astype(np.int64), D.c_whole, D.r_whole, D.group, C.corners)
        self.pairs = (C.I, C.K, C.bases(m), float(collide.on_meshes(m) / 2))
        self.draft = (D.cH, D.coff, D.pc, D.pr, D.pn, D.cT, D.cnodes, D.eps)
        self.broad, self.certs, self.graph, self.placement = pr._groups[key].args, tuple(pr.tables.args), D.cgraph, C.placement

    @classmethod
    def of(cls, space) -> Batch | None:
        """The batch of an engine's space, or None where the one-pose path is the only one (no meshes, no error ball, a design variant, bolted mounts in contact)."""
        if space not in cls._of:
            c = space.collider
            ok = c is not None and space.err is not None and space.limits is not None and not c._moved and not space.prober.bolted_hit(space.margin)
            cls._of[space] = cls(space) if ok else None
        return cls._of[space]

    def _block(self, rows, Q, RP, TP, a: int, b: int) -> NDArray[np.int64]:
        """The poses of rows[a:b] (solved: joints Q, plate RP, TP) the batch does not pass -> their indices (global)."""
        P, pose, q = self.P0, rows[a:b], Q[a:b]
        n = b - a
        with np.errstate(all="ignore"):  # a flagged pose's junk: not judged
            k = errbatch.kinematic(P, pose, q, RP[a:b], TP[a:b], self.err)
            Rb, tb = self.placement.ball_states(Ball(P, k["qb"].reshape(-1, 6, 6), (k["Tb"][0].reshape(-1, 3, 3), k["Tb"][1].reshape(-1, 3)), None, None))
            Rs, ts = self.placement.ball_states(Ball(P, q, (RP[a:b], TP[a:b]), None, None))
        flag, out = k["flag"], np.empty(n, np.int64)
        g = self.graph
        stamp = np.zeros(1, np.int64)
        graph = (g.ptr, g.idx, g.ok, g.hm, np.zeros(len(g.seen), np.int64), np.empty(len(g.stack), np.int64), stamp)
        probe_block(
            flag,
            q,
            k["dq"],
            k["ratio"],
            float(k["rigid"]),
            Rs,
            ts,
            Rb.reshape(n, 27, *Rb.shape[1:]),
            tb.reshape(n, 27, *tb.shape[1:]),
            self.limits,
            self.parts,
            self.pairs,
            self.draft,
            self.broad,
            self.certs,
            graph,
            out,
        )
        return a + np.flatnonzero(flag | (out != PASS))

    def first_stop(
        self,
        P: Platform,
        rows: NDArray[np.float64],
        cancelled: Callable[[], bool] = lambda: False,
        progress: Callable[[float], None] | None = None,
    ) -> int | None:
        """The index of the first of `rows` (n×6, finite) `Space.check` stops in FAST, asked in order from platform P's state; None: all pass.
        P ends where the one-pose walk leaves it (before the stopped pose, or after the last). Under the engine's lock."""
        n, run = len(rows), _Run(P, rows)
        answer, stopped = None, False
        workers = threads()
        pend: deque[tuple[int, int, Future[NDArray[np.int64]]]] = deque()
        with ThreadPoolExecutor(workers) as ex:
            try:
                while True:
                    if cancelled():
                        answer, stopped = (pend[0][0] if pend else run.nxt), True
                        break
                    while run.nxt < run.limit and len(pend) < INFLIGHT * workers:
                        a, b = run.feed()
                        if b > a:
                            pend.append((a, b, self._submit(ex, rows, run, a, b)))
                    if not pend:
                        answer = run.limit if run.limit < n else None  # the pose the prepass could not solve, if every one before it passed
                        break
                    a, b, f = pend[0]
                    if not f.done():
                        wait([f], timeout=POLL)
                        continue
                    pend.popleft()
                    if (answer := self._confirm(P, rows, f.result(), run)) is not None:
                        break
                    if progress is not None:
                        progress(b / n)
            finally:
                for _, _, f in pend:
                    f.cancel()
        at = n if answer is None else answer
        if not stopped:
            self._canary(P, rows, at, run.before)
        P.restore(run.before(at))
        return answer

    def _submit(self, ex: ThreadPoolExecutor, rows: NDArray[np.float64], run: _Run, a: int, b: int) -> Future[NDArray[np.int64]]:
        """Block [a, b) to a thread: the first block of the process's first walk on this thread instead, which loads the kernels (numba's first
        call of a cached or new kernel from several threads at once crashed the process: its loading is not safe to race)."""
        if self._loaded:
            return ex.submit(self._block, rows, run.Q, run.RP, run.TP, a, b)
        done: Future[NDArray[np.int64]] = Future()
        done.set_result(self._block(rows, run.Q, run.RP, run.TP, a, b))
        self._loaded = True
        return done

    def _confirm(self, P: Platform, rows: NDArray[np.float64], flagged: NDArray[np.int64], run: _Run) -> int | None:
        """The first of the flagged poses `check` itself stops, from its own start state (step 3), or None."""
        for g in flagged:
            P.restore(run.before(int(g)))
            if self.sp.check(P, rows[g].tolist(), FAST)["stop"] is not None:
                return int(g)
        return None

    def _canary(self, P: Platform, rows: NDArray[np.float64], upto: int, before: Callable[[int], tuple]) -> None:
        """Step 5: CANARY of the poses before `upto`, spread, asked of `check`; Disagrees if it stops any."""
        for g in np.unique(np.linspace(0, upto - 1, min(CANARY, upto)).astype(int)) if upto else []:
            P.restore(before(int(g)))
            if self.sp.check(P, rows[g].tolist(), FAST)["stop"] is not None:
                raise Disagrees(f"pose {int(g)} passed the batch and `check` stops it")
