"""A block of poses asked of the FAST wall at once, on the threads, with the verdict `Space.check` gives each (the walk: space/walkcover.py).

What it replaces: `Space.check(pose, FAST)` pose by pose. Of ~0.7 ms a pose, the compiled kernels (the error ball's IK, the placements' pads,
the pair certificates) are ~65 %, the numpy glue between them the rest, and the glue is what holds the GIL: threads over whole `check`s do
not scale. Here the glue runs once per block with a leading pose axis (space/errbatch.py: the pose side; Batch.flags: the placements) and
every kernel loop is one nogil call over the block (space/walkkern.py), so the threads' time is in the kernels and they scale with the
cores. No processes: a process would carry its own engine (~650 MB); the threads share this one, read-only.

Why a pose passes here only if it passes `check` (the safety argument; tests/test_walkbatch.py holds each step):
  1. A pose's FAST verdict is a function of the pose and the tracked IK state (qs, last) alone: the probe reads nothing remembered
     (space/probe.py; tests/test_space_history.py), and `check` leaves a platform where `solve` left it when the pose passes. So if every
     pose before i passes, the state `check` meets at i is the one the prepass here (Run) has: it solves the poses in order with the same
     kernel on the same arguments (Platform.solve's ikwalk.walk), so the same bits.
  2. Each pose of a block is judged on that state by the same operations `check` runs, on the same values (errbatch, walkkern): every
     numpy operation here is elementwise, a per-matrix gufunc (matmul, svd, einsum over the last axes) or a column-independent kernel, whose
     per-pose result does not depend on how many poses share the call, and every kernel is the one `check` calls. The pose side's
     intermediates (the ball's states and joints, the swings, ratios, reach residuals, σ, the placements) are bit-equal to the one-pose
     path's on random poses to the workspace's edge (tests/test_walkbatch.py); the σ margin (SIGMA_GUARD) holds even where a LAPACK call
     rounds differently.
  3. A pose the batch does not pass — a stop, or anything it would not answer exactly (a state the walked solve would subdivide, a
     non-finite pad) — is flagged, not judged: the caller asks `Space.check` itself of the flags it needs decided (Batch.stops). A pose
     the batch passes passes `check` (step 2): no pose `check` stops is passed here, at any ball (the ladder's twins' engines are Batches
     too); a pose flagged that `check` passes is only extra work.
  4. The walk's result is checked on the way out against `check` on a sample (space/walkcover.py: Disagrees).

One walk at a time per engine: it runs under the engine's lock (Space.first_stop), the lock every query on an engine takes. No kernel here
is `parallel=True` (numba's threading layer, which on this platform is `workqueue`, is not safe for concurrent parallel regions): the
threads are Python's, each calling nogil serial kernels on arrays of its own, the engine's constants read-only and each block's
scratch (the Gilbert and certificate-table search stacks: Batch.scratch) its own. The first block of a Batch runs on the calling thread: numba's first call of a kernel from several threads at
once crashed the process.
"""

from __future__ import annotations

import os
import weakref

import numpy as np
import psutil
from numpy.typing import NDArray

from core import procpool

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
    """Threads a walk runs: SP2_WALK_THREADS (a positive integer) at most, else the cores. In a job with a grant (tools/lane.sh, jobdesk; a
    pool worker's share, core/procpool.py) never more than it, and those cores are reserved; else never more than the cores idle now (the
    live twin's hub keeps its cores: threads past the idle ones only time-slice). ValueError for a bad SP2_WALK_THREADS."""
    cores = os.cpu_count() or 1
    v = os.environ.get("SP2_WALK_THREADS", "")
    if v and not (v.isascii() and v.isdigit() and int(v) >= 1):
        raise ValueError(f"SP2_WALK_THREADS={v!r}: want a positive integer")
    cap = int(v) if v else cores
    if os.environ.get("NUMBA_NUM_THREADS") or (v and os.environ.get("SP2_LANE_GRANT")):
        return min(cap, procpool.granted())
    return max(1, min(cap, round(cores * (1 - psutil.cpu_percent(0.1) / 100))))


class Run:
    """One walk's prepass (step 1): the poses solved in order on P's own state in blocks as the threads need them, each pose's joints and plate
    transform recorded (Q, RP, TP), so the state before any pose is known."""

    def __init__(self, P: Platform, rows: NDArray[np.float64]):
        n, self.P, self.rows = len(rows), P, rows
        self.s0 = P.save()
        self.last, self.qs = self.s0[1].copy(), self.s0[0].copy()
        self.Q, self.RP, self.TP = np.empty((n, 6, 6)), np.empty((n, 3, 3)), np.empty((n, 3))
        self.ok, self.jump, self.work = np.empty(6, np.bool_), np.empty(6, np.bool_), ikwalk.scratch(P.depth)
        self.nxt, self.limit = 0, n  # the next pose to hand out; the first pose the prepass cannot solve (n: none)

    def feed(self) -> tuple[int, int]:
        """Solve the next block -> its poses [a, b) (b == a: the pose at a does not solve; the limit)."""
        a = self.nxt
        b = min(a + BLOCK, len(self.rows))
        solved = prepass(
            self.P.args,
            self.rows[a:b],
            self.last,
            self.qs,
            MAX_JOINT_STEP,
            self.P.depth,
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
        self.loaded = False  # the kernels loaded by a block run on the calling thread (space/walkcover.py)
        pr, D = space.prober, space.prober.drift
        self.P0, self.err = space.platform(), space.err
        key = (True, space.partners)
        pr._among(key)
        m, limits = space.margin, space.limits
        self.limits = (limits._rows, bool(space.partners and limits.extra))
        self.parts = (
            np.asarray(C.slot, np.int64),
            D.body[:, 0].astype(np.int64),
            D.body[:, 1].astype(np.int64),
            D.c_whole,
            D.r_whole,
            D.group,
            C.corners,
        )
        self.pairs = (C.I, C.K, C.bases(m), float(collide.on_meshes(m) / 2))
        self.draft = (D.cH, D.coff, D.pc, D.pr, D.pn, D.cT, D.cnodes, D.eps)
        self.broad, self.certs, self.graph, self.placement = (
            pr._groups[key].args,
            tuple(pr.tables.args),
            D.cgraph,
            C.placement,
        )

    @classmethod
    def of(cls, space) -> Batch | None:
        """The batch of an engine's space, or None where the one-pose path is the only one (no meshes, no error ball, a design variant, bolted mounts in contact)."""
        if space not in cls._of:
            c = space.collider
            ok = (
                c is not None
                and space.err is not None
                and space.limits is not None
                and not c._moved
                and not space.prober.bolted_hit(space.margin)
            )
            cls._of[space] = cls(space) if ok else None
        return cls._of[space]

    def scratch(self) -> tuple[tuple, tuple]:
        """One block's own scratch -> (the clearance tables' args, the hull graphs' args), the engine's read-only arrays shared and every array the
        compiled loops write (the tables' search stack; the graphs' seen, stack and stamp) fresh: the engine's own are the one-pose path's, and
        a second thread writing the same stack crashed the process."""
        g, tables = self.graph, self.certs
        certs = (*tables[:-4], *(np.empty_like(a) for a in tables[-4:]))
        graph = (
            g.ptr,
            g.idx,
            g.ok,
            g.hm,
            np.zeros(len(g.seen), np.int64),
            np.empty(len(g.stack), np.int64),
            np.zeros(1, np.int64),
        )
        return certs, graph

    def flags(
        self, pose: NDArray[np.float64], q: NDArray[np.float64], Rp: NDArray[np.float64], tp: NDArray[np.float64]
    ) -> NDArray[np.bool_]:
        """Which of `pose` (n×6, solved: joints q n×6×6, plate Rp n×3×3, tp n×3) the batch does not pass, at this engine's error ball."""
        P = self.P0
        n = len(pose)
        with np.errstate(all="ignore"):  # a flagged pose's junk: not judged
            k = errbatch.kinematic(P, pose, q, Rp, tp, self.err)
            Rb, tb = self.placement.ball_states(
                Ball(
                    P, k["qb"].reshape(-1, 6, 6), (k["Tb"][0].reshape(-1, 3, 3), k["Tb"][1].reshape(-1, 3)), None, None
                )
            )
            Rs, ts = self.placement.ball_states(Ball(P, q, (Rp, tp), None, None))
        flag, out = k["flag"], np.empty(n, np.int64)
        certs, graph = self.scratch()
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
            certs,
            graph,
            out,
        )
        return flag | (out != PASS)

    def stops(self, P: Platform, pose: NDArray[np.float64], state: tuple) -> bool:
        """Whether `Space.check` of this engine's space stops `pose` from the platform state `state` (P is the caller's, left as check leaves it)."""
        P.restore(state)
        return self.sp.check(P, pose.tolist(), FAST)["stop"] is not None
