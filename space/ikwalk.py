"""Platform.solve's walk (space/tracked_platform.py) in one compiled call: the same
attempts in the same order as the recursion it replaces — a step that turns
any joint more than max_step, or passes a crank near its branch point
(flip), is tried again from its midpoint first, max_depth times down — on
the same kernels (ikpose.targets, ik.solve_legs), so the joint vectors are the
same bits. Python's per-attempt overhead (~50 µs, ~10 attempts a solve from
zero) was most of a solve.
"""

from __future__ import annotations

import numpy as np

from source.jitcache import fresh

from .ik import _wrap, njit, solve_legs
from .ikpose import targets

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


def scratch(max_depth: int) -> tuple:
    """walk's work arrays: the attempt's pose, plate and mount targets, prev,
    the legs' answers; the stack of poses and depths; the legs' residuals."""
    return (
        np.empty((1, 6)),
        np.empty((1, 3, 3)),
        np.empty((1, 3)),
        np.empty((1, 6, 3, 3)),
        np.empty((1, 6, 3)),
        np.empty((1, 6, 6)),
        np.empty((1, 6, 6)),
        np.empty((1, 6), np.bool_),
        np.empty((1, 6), np.int64),
        np.empty((1, 6), np.bool_),
        np.empty((max_depth + 1, 6)),
        np.empty(max_depth + 1, np.int64),
        np.empty((1, 6, 3)),
    )


@njit()
def walk(
    P,
    W,
    lower,
    upper,
    d0,
    rod,
    pivot,
    c,
    e1,
    e2,
    ref,
    center,
    MR,
    Mt,
    branch,
    pose,
    last,
    qs,
    max_step,
    max_depth,
    ok,
    jump,
    Tp_R,
    Tp_t,
    work,
):
    """From (qs, last) to pose. True: qs, last at pose and (Tp_R, Tp_t) its
    plate transform (filled); False: ok, jump (6 bool) filled, qs and last
    partway (the caller keeps its own). The recursion this is:
        walk(pose, d): attempt pose from qs; a leg fails -> fail (ok, no jump);
          a leg jumps: d ≥ max_depth -> fail (~jump, jump),
                       else walk((pose + last)/2, d + 1), then walk(pose, d + 1);
          else qs, last = q, pose."""
    pose1, Rp, tp, Rt, tt, prev, q, okb, br, flip, stack, depth, res = work
    sp = 0
    stack[0, :] = pose
    depth[0] = 0
    while True:
        pose1[0, :] = stack[sp]
        prev[0, :, :] = qs
        targets(pose1, center, MR, Mt, Rp, tp, Rt, tt)
        solve_legs(P, W, lower, upper, d0, rod, pivot, c, e1, e2, ref, Rt, tt, prev, branch, q, okb, br, flip, res)
        for i in range(6):
            if not okb[0, i]:
                for k in range(6):
                    ok[k], jump[k] = okb[0, k], False
                return False
        bad = False
        for i in range(6):
            m = 0.0
            for j in range(6):
                m = max(m, abs(_wrap(q[0, i, j] - qs[i, j])))
            jump[i] = flip[0, i] or m > max_step
            bad = bad or jump[i]
        if bad:
            if depth[sp] >= max_depth:  # likely a branch flip: fail the legs that jumped
                for k in range(6):
                    ok[k] = not jump[k]
                return False
            for k in range(6):
                stack[sp + 1, k] = (stack[sp, k] + last[k]) / 2
            depth[sp + 1] = depth[sp] + 1
            sp += 1
            continue
        qs[:, :] = q[0]
        last[:] = stack[sp]
        if sp == 0:
            Tp_R[:, :], Tp_t[:] = Rp[0], tp[0]
            return True
        sp -= 1
        depth[sp] += 1  # the step itself again, from the midpoint, one level down
