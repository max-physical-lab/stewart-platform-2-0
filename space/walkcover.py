"""A trajectory's ticks proven covered by certified error balls, asked of the FAST wall in blocks on threads (space/walkbatch.py).

What it replaces: `for pose in poses: Space.check(pose, FAST)` (host/safety/admission.py script) — every tick pose asked of the wall with
the operational error ball e, the first one refused being the trajectory's `bad`.

The cover (the lemma space/box.py and space/project.py climb use; m: project.py ball_measure, a norm, |Δxyz| + ρ·Σ|Δangle|). A checkpoint
pose c the wall passes with the ladder's ball of radius E = e·2^k (space/project.py ladder: 2e, 4e) has every pose of B(c, E) feasible.
A tick y with m(y − c) ≤ E − e has its own e-ball inside B(c, E) (the triangle inequality), so y is covered — passes — without an e-check
of its own, and so is the motion between covered ticks (the balls' convexity: ticks within the same B(c, E − e), consecutive in the
trajectory, are joined by a segment inside it). The planned order, per segment of SEGMENT ticks: the 4e ball first, at a checkpoint chosen
to cover as many consecutive ticks as fit within 3e of it (plan); the spans whose checkpoint fails are planned again with the 2e ball
(each tick within e); what neither covers is asked pose by pose with e, exactly as the one-pose walk asks it. The tracked IK branch is
unchanged: a prepass solves every tick in order on a platform of its own (the state a checkpoint, or a tick, meets is the one
`Space.check` would have there; module doc of space/walkbatch.py), and a covered tick's tracked solution is its checkpoint ball's:
the joints are analytic over the ball (every ratio < 1 is part of a pass: space/error.py), so the continuation along the trajectory
inside it is unique.

What this proves and what it does not — the semantics, user-approved (2026-12-07):
  * Every tick of a trajectory the walk passes is inside the error ball of a pose the wall certified with that ball (own: its own e-ball,
    where it was asked pose by pose). The bar is the cover, no longer "the same verdict as the pose-by-pose e-check":
  * (1) a tick whose own e-check would fail from loose bounds may pass here if a larger certified ball covers it (never the other way:
    a tick the walk refuses is one no certified ball covers and whose e-check fails, asked of `Space.check` itself; so the first pose
    refused here is never earlier than the one-pose walk's, equal where the one-pose walk's refusal is uncovered);
  * (2) it relies on the ladder above e, which space/climbaudit.py audits at 2e and 4e (in every `space.audit` run) but does not prove:
    the error ball's bounds (space/nbfall.py FORM) were fitted at e. The ASSUMED of space/box.py is the same one.
What stays: the reject side (a span whose large ball fails falls back to the finer balls and then to per-tick e-checks, each flagged tick
confirmed by `Space.check` from its own start state), the script side (speed, the cranks' acceleration: per tick, host/rules/scriptmath.py),
the prepass. A walk's passes are checked on the way out: CANARY checkpoints and CANARY ticks spread over what it passed are asked of
`Space.check` of their own ball; any refusal means this platform's numerics are not the ones space/walkbatch.py's step 2 holds on
(Disagrees), and the walk is redone by `check` alone.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait

import numpy as np
from numpy.typing import NDArray

from .project import LADDER, ball_measures, ladder
from .tracked_platform import Platform
from . import walkbatch
from .walkbatch import Batch, Disagrees, Run, threads

COVER = 1 + 1e-9  # the float error of the cover's bound (space/box.py)
SEGMENT = 4096  # ticks a pass over the levels takes at once at most: a refusal is found within one, and every level's checkpoints fill the threads' blocks
FIRST = 256  # the first segment's ticks, doubling to SEGMENT: a trajectory refused early has not paid for more than twice what it needed
LEVELS = tuple(range(LADDER, 0, -1))  # the balls tried above e, largest first (ladder index: radius e·2^k)

last: dict[
    str, object
] = {}  # the last walk's tally (tools/walktime.py): ticks, per level the ticks covered and the checkpoints asked, ticks asked alone


def _first_beyond(Y: NDArray[np.float64], rho: float, c: int, i: int, j: int, R: float) -> int:
    """The first tick of [i, j) farther than R from tick c's pose in the ball's measure (j: none)."""
    w = 64
    while i < j:
        k = min(i + w, j)
        if len(bad := np.flatnonzero(ball_measures(Y[i:k] - Y[c], rho) > R)):
            return i + int(bad[0])
        i, w = k, w * 2
    return j


def plan(Y: NDArray[np.float64], rho: float, i: int, j: int, R: float) -> list[tuple[int, int, int]]:
    """Ticks [i, j) of Y (n×6) cut into spans (first, centre tick, end) of consecutive ticks, each within R (measure) of its centre's pose,
    as long as it can be: from the span's start, the ticks within 2R, the centre the middle tick, the span cut at the first tick the centre
    does not reach, again until it does (a centre at the start always does: one tick, at the least)."""
    out = []
    while i < j:
        end = _first_beyond(Y, rho, i, i + 1, j, 2 * R)
        while True:
            c = (i + end - 1) // 2
            if (cut := _first_beyond(Y, rho, c, i, end, R)) == end:
                break
            if cut <= i:
                c, end = i, _first_beyond(Y, rho, i, i + 1, j, R)
                break
            end = cut
        out.append((i, c, end))
        i = end
    return out


def _runs(todo: NDArray[np.bool_]) -> Iterator[tuple[int, int]]:
    """The maximal runs [i, j) of True in todo."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], todo.view(np.int8), [0]])))
    yield from zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True)


class _Cancelled(Exception):
    def __init__(self, at: int):
        self.at = at


class Walk:
    """One walk of `rows` from platform P's state, on the engine of P's space (under its lock). Walk(...).run() -> the first tick refused or None."""

    def __init__(
        self,
        space,
        P: Platform,
        rows: NDArray[np.float64],
        cancelled: Callable[[], bool],
        progress: Callable[[float], None] | None,
    ):
        self.sp, self.P, self.rows, self.cancelled, self.progress = space, P, rows, cancelled, progress
        self.e, self.rho = float(space.err["e"]), float(space.err["rho"])
        self.run_ = Run(P, rows)
        self.workers = threads()
        batches = [Batch.of(s) for s in ladder(space)]
        self.batches = batches
        self.cover = all(b is not None for b in batches)
        self.covered: list[
            tuple[int, int, int, int]
        ] = []  # the spans a checkpoint's ball covered: (ladder level, first tick, checkpoint tick, end)
        self.passed: list[NDArray[np.int64]] = []  # ticks e-checked and passed
        self.tally = {
            "ticks": 0,
            "covered": dict.fromkeys(LEVELS, 0),
            "checkpoints": dict.fromkeys(LEVELS, 0),
            "alone": 0,
        }

    def _submit(self, ex: ThreadPoolExecutor, batch: Batch, idx: NDArray[np.int64]) -> Future[NDArray[np.bool_]]:
        """The ticks idx to a thread -> the flags of Batch.flags. A batch's first block runs here instead: numba's first call of a kernel from
        several threads at once crashed the process (its loading is not safe to race)."""
        r = self.run_

        def job() -> NDArray[np.bool_]:
            return batch.flags(self.rows[idx], r.Q[idx], r.RP[idx], r.TP[idx])

        if batch.loaded:
            return ex.submit(job)
        done: Future[NDArray[np.bool_]] = Future()
        done.set_result(job())
        batch.loaded = True
        return done

    def _blocks(
        self, ex: ThreadPoolExecutor, batch: Batch, idx: NDArray[np.int64]
    ) -> Iterator[tuple[NDArray[np.int64], NDArray[np.bool_]]]:
        """Ticks idx (ascending) in blocks on the threads -> (a block's ticks, its flags), in order. _Cancelled where the cancel is asked for."""
        size = max(8, min(walkbatch.BLOCK, -(-len(idx) // self.workers)))
        chunks, pend, nxt = [idx[s : s + size] for s in range(0, len(idx), size)], deque(), 0
        try:
            while nxt < len(chunks) or pend:
                if self.cancelled():
                    raise _Cancelled(int(pend[0][0][0] if pend else chunks[nxt][0]))
                while nxt < len(chunks) and len(pend) < walkbatch.INFLIGHT * self.workers:
                    pend.append((chunks[nxt], self._submit(ex, batch, chunks[nxt])))
                    nxt += 1
                ch, f = pend[0]
                while not f.done():
                    if self.cancelled():
                        raise _Cancelled(int(ch[0]))
                    wait([f], timeout=walkbatch.POLL)
                pend.popleft()
                yield ch, f.result()
        finally:
            for _, f in pend:
                f.cancel()

    def _cover(self, ex: ThreadPoolExecutor, level: int, a: int, todo: NDArray[np.bool_]) -> None:
        """Ticks a+todo: the ball of this ladder level planned over them, its checkpoints asked; a span whose checkpoint passes is covered."""
        R = (2**level - 1) * self.e / COVER
        spans = [s for i, j in _runs(todo) for s in plan(self.rows, self.rho, a + i, a + j, R)]
        if not spans:
            return
        batch = self.batches[level]
        assert batch is not None
        flag = np.concatenate([f for _, f in self._blocks(ex, batch, np.array([c for _, c, _ in spans]))])
        self.tally["checkpoints"][level] += len(spans)
        for (i, c, j), bad in zip(spans, flag, strict=True):
            if not bad:
                todo[i - a : j - a] = False
                self.covered.append((level, i, c, j))
                self.tally["covered"][level] += j - i

    def _segment(self, ex: ThreadPoolExecutor, a: int, end: int) -> int | None:
        """Ticks [a, end) judged -> the first refused, or None."""
        todo = np.ones(end - a, np.bool_)
        for level in LEVELS if self.cover else ():
            self._cover(ex, level, a, todo)
        b0, idx = self.batches[0], a + np.flatnonzero(todo)
        self.tally["alone"] += len(idx)
        assert b0 is not None  # Walk is made only where Batch.of(space) is (Space.first_stop)
        for ch, f in self._blocks(ex, b0, idx):
            for g in ch[f]:  # the flagged, in order: the first `check` itself refuses
                if b0.stops(self.P, self.rows[g], self.run_.before(int(g))):
                    return int(g)
            self.passed.append(ch[~f])
        return None

    def run(self) -> int | None:
        n, r = len(self.rows), self.run_
        answer, stopped = None, False
        with ThreadPoolExecutor(self.workers) as ex:
            try:
                a, size = 0, min(FIRST, SEGMENT)
                while a < n:
                    b = min(a + size, n)
                    if self.cancelled():
                        raise _Cancelled(a)
                    while r.nxt < b and r.nxt < r.limit:
                        r.feed()
                    end = min(b, r.limit)
                    if end > a and (answer := self._segment(ex, a, end)) is not None:
                        break
                    if (
                        end < b
                    ):  # the pose the prepass could not solve, every one before it passed: `check`'s first step refuses it
                        answer = r.limit
                        break
                    if self.progress is not None:
                        self.progress(b / n)
                    a, size = b, min(2 * size, SEGMENT)
            except _Cancelled as c:
                answer, stopped = c.at, True
        at = n if answer is None else answer
        self.tally["ticks"] = at
        last.clear()
        last.update(self.tally, threads=self.workers)
        if not stopped:
            self._canary(at)
        self.P.restore(r.before(at))
        return answer

    def _canary(self, upto: int) -> None:
        """What the walk passed, sampled, asked of `check` at its own ball (Disagrees on any refusal)."""
        passed = np.concatenate(self.passed) if self.passed else np.empty(0, np.int64)
        picks = [(0, int(t)) for t in _spread(passed[passed < upto])] + [
            (k, c) for k, _, c, _ in _spread_pairs([x for x in self.covered if x[2] < upto])
        ]
        for level, t in picks:
            b = self.batches[level]
            assert b is not None
            if b.stops(self.P, self.rows[t], self.run_.before(t)):
                raise Disagrees(f"tick {t} passed the batch at ladder level {level} and `check` stops it")


def _spread(a: NDArray[np.int64]) -> NDArray[np.int64]:
    return a[np.unique(np.linspace(0, len(a) - 1, min(walkbatch.CANARY, len(a))).astype(int))] if len(a) else a


def _spread_pairs(a: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    return [a[i] for i in np.unique(np.linspace(0, len(a) - 1, min(walkbatch.CANARY, len(a))).astype(int))] if a else []
