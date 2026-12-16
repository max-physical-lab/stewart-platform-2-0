"""The compiled loops of the batched FAST walk (space/walkbatch.py): each runs a kernel the one-pose check (space/space.py check) runs, over a
block of poses, with the GIL released (nogil), so threads over blocks scale. No loop here computes anything of its own: each calls the
same compiled function the one-pose path calls, on the same arguments, so its bits are the one-pose path's (tests/test_walkbatch.py)."""

from __future__ import annotations

import math

import numpy as np

from kin.crankkernel import euler_rpy
from source.jitcache import fresh

from .drift import GILBERT, _gather
from .ik import njit
from .ikpose import extremes
from .ikwalk import walk
from .limits import _any
from .nbbroad import boxed
from .nbgeom import pads
from .nbprobe import first
from .reach import legs

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

PASS, NONFINITE, LIMIT, COLLIDES = (
    0,
    1,
    2,
    3,
)  # probe_block's verdicts: nothing found; a pad that is not finite (the one-pose path raises); a joint past its range; a pair no certificate clears


@njit()
def prepass(args, poses, last, qs, max_step, max_depth, q, Rp, tp, ok, jump, work) -> int:
    """Platform.solve (space/ikwalk.py walk, the same kernel on the same arguments) on each of `poses` in order from (last, qs) -> how many solved;
    the joint vectors q (n×6×6) and plate transforms (Rp n×3×3, tp n×3) of those, filled. (last, qs) end where the last solved pose left them, or
    partway through the first that does not (the caller keeps its own). A pose that does not solve is the index returned."""
    for n in range(poses.shape[0]):
        a = (*args, poses[n], last, qs, max_step, max_depth, ok, jump, Rp[n], tp[n], work)
        if not walk(*a):  # pyright: ignore[reportCallIssue]  # numba forwards the legs' tuple; pyright cannot count it
            return n
        q[n] = qs
    return poses.shape[0]


@njit()
def extremes_many(poses, center, e, rho, out):
    """space/ikpose.py extremes for each pose -> out n×12×6 (filled)."""
    for n in range(poses.shape[0]):
        extremes(poses[n], center, e, rho, out[n])


@njit()
def euler_many(R, out):
    """kin's euler_rpy of each matrix of R (n×3×3) -> out n×3 (filled)."""
    for n in range(R.shape[0]):
        a = euler_rpy(R[n])
        for j in range(3):
            out[n, j] = a[j]


@njit()
def reach_many(L, Rt, tt, prev, branch, out):
    """space/reach.py legs at each pose's mount targets (Rt n×6×3×3, tt n×6×3) from its own joint vectors prev (n×6×6) -> out n×6×3 (filled).
    L: the leg arrays (P, W, lower, upper, d0, rod, pivot, c, e1, e2)."""
    P, W, lower, upper, d0, rod, pivot, c, e1, e2 = L
    for n in range(Rt.shape[0]):
        legs(
            P, W, lower, upper, d0, rod, pivot, c, e1, e2, Rt[n : n + 1], tt[n : n + 1], prev[n], branch, out[n : n + 1]
        )


@njit()
def probe_block(
    skip,
    q,
    dq,
    ratio,
    rigid,
    Rs,
    ts,
    Rb,
    tb,
    limits,
    parts,
    pairs,
    draft,
    broad,
    certs,
    graph,
    out,
):
    """Space.check's FAST probe (space/probe.py _probe) on each pose of a block that `skip` does not skip -> out[n] (PASS where skipped): the joint
    ranges shrunk by dq, then the error ball's placements (Rs n×slots×3×3 the pose's, Rb n×B×slots×3×3 the ball's; ratio n×6×6 each body's, rigid the
    plate's), their pads, the broad phase, and the first pair no fast certificate clears (space/nbprobe.py first). Constants, as the one-pose path
    reads them: limits (rows, partners), parts (slot, leg, body, c_whole, r_whole, group, corners), pairs (I, K, bases, grow: the broad phase's
    margin/2), draft (cH, coff, pc, pr, pn, cT, cnodes, eps), broad (the Grouped args), certs (the tables' args);
    graph: the vertex graphs of the certificate hulls (ptr, idx, ok, hm) and this block's own scratch (seen, stack, stamp: a thread's)."""
    rows, partners = limits
    slot, leg, body, cw, rw, group, corners = parts
    I, K, B, grow = pairs
    cH, coff, pc, pr, pn, cT, cnodes, eps = draft
    n_parts = len(slot)
    DR, Dt = np.empty((Rb.shape[1] + 1, n_parts, 3, 3)), np.empty((Rb.shape[1] + 1, n_parts, 3))
    rr = np.empty(n_parts)
    cand = np.empty(len(I), np.int64)
    for m in range(q.shape[0]):
        out[m] = PASS
        if skip[m]:
            continue
        if _any(q[m], dq[m], True, rows, partners):
            out[m] = LIMIT
            continue
        _gather(Rs[m], ts[m], Rb[m], tb[m], slot, DR, Dt)
        for p in range(n_parts):
            rr[p] = ratio[m, leg[p], body[p]] if leg[p] >= 0 else rigid
        pad = pads(DR, Dt, cw, rw, rr, group)
        bad = False
        for p in range(n_parts):
            bad = bad or not math.isfinite(pad[p])
        if bad:
            out[m] = NONFINITE
            continue
        c = boxed(DR[0], Dt[0], corners, grow + pad, I, K, cand, *broad)
        a = (
            cand[:c].copy(),
            I,
            K,
            B,
            DR,
            Dt,
            rr,
            pad,
            cw,
            rw,
            cH,
            coff,
            pc,
            pr,
            pn,
            *cT,
            cnodes,
            eps,
            GILBERT,
            *certs,
            q[m],
            dq[m],
            graph,
        )
        if first(*a) >= 0:
            out[m] = COLLIDES
