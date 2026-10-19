"""Skipping a declared contact pair's narrowphase while it provably cannot
touch: pure performance, the same contacts and so the same bits (MuJoCo's
narrowphase on the model's declared pairs is ~40 % of mj_step, and nearly all of
them are millimetres apart nearly all the time).

The bound. A joint's motion moves any point of a geom by at most its angle
× the point's distance to the joint's axis (a hinge; a ball's anchor, a free
body's origin) or its own displacement (a free body's, a slide's). That
distance is at most `reach` R_jg, the same at every configuration: the
joints from j down the tree to g's body each turn about an anchor fixed in
the frame the joint above leaves, so consecutive anchors stay a fixed
distance apart, as do the last one and the geom's centre; R_jg is the first
of those points' distance from j's axis (both fixed in the frame j turns),
plus the links after it, plus the geom's bounding radius (taken once, at
qpos0; a slide below a turning joint would stretch the links: refused).
So between two configurations no point of geom g moves farther than
D_g = Σ_j |Δq_j|·R_jg (+ |Δx_j| for a free body), and a pair's distance
falls by at most D_g1 + D_g2. A pair measured d apart (mj_geomDistance, on
the geom poses MuJoCo last computed) is at least d − Σ(D_g1 + D_g2) apart
at every later configuration the sum covers (Δq: qpos now less qpos at the
last step: whatever moved it, the integrator or Python).

The gate. While that lower bound exceeds the pair's margin + gap + SLACK
(the distance's tolerance), the pair's margin is set to −(rbound1 + rbound2):
MuJoCo's own bounding-sphere filter, distance² > (rbound1 + rbound2 +
margin)², then drops it before its narrowphase, as it drops pairs whose
spheres are apart. Once the bound falls to the threshold it is measured
again (or opened: its margin restored). A measured pair is shut only if its
bound stays above the threshold for LIFE more steps at this step's pace:
while the plate moves fast a pair barely apart would otherwise be measured
again every step or two (a measurement, 0.7–1.1 µs, costs about what its
narrowphase does), so it is left open for RECHECK steps instead. A gated
pair is one the narrowphase would find no contact for, so the contacts, and
everything after, are the same (tests/test_gate.py: bit for bit against the
ungated plant through falls with contacts and through fast heaves).
"""

from __future__ import annotations

import math

import llvmlite.binding as llvm
import mujoco
import numba
import numpy as np
from numba import types

from source.jitcache import fresh

from .mjlib import LIBMUJOCO

fresh(__file__)
llvm.load_library_permanently(LIBMUJOCO)
_ptr = types.uintp
_mj_geomDistance = types.ExternalFunction("mj_geomDistance",
                                          types.float64(_ptr, _ptr, types.intc, types.intc, types.float64, _ptr))

SLACK = 1e-5  # m: above the distance's own tolerance (GJK at ccd_tolerance 1e-6)
DMAX = 1.0  # m: mj_geomDistance's cut (a pair farther apart reads as this)
RECHECK = 20  # steps before an open pair (too close to gate) is measured again
LIFE = 5  # steps at the current pace a pair must stay provably apart to be shut (else it opens for RECHECK)


def _joints(m: mujoco.MjModel, b: int) -> list[int]:
    """The joints that move body b, root first (a body's own in MuJoCo's order)."""
    bodies = []
    while b > 0:
        bodies.append(b)
        b = int(m.body_parentid[b])
    return [k for c in reversed(bodies) for k in range(m.body_jntadr[c], m.body_jntadr[c] + m.body_jntnum[c])]


def reach(m: mujoco.MjModel, d: mujoco.MjData, j: int, g: int) -> float:
    """R_jg: the most any point of geom g can be from joint j's axis (a hinge) or anchor (a ball, a free
    body's origin), at any configuration (d: m's kinematics at any one)."""
    js = _joints(m, int(m.geom_bodyid[g]))
    if j not in js:
        raise ValueError(f"geom {g} is not below joint {j}")
    below = js[js.index(j) + 1:]
    if m.jnt_type[j] != mujoco.mjtJoint.mjJNT_SLIDE and (m.jnt_type[below] == mujoco.mjtJoint.mjJNT_SLIDE).any():
        raise ValueError(f"a slide between joint {j} and geom {g}: their distance is not fixed")
    pts = [d.xanchor[k] for k in below] + [d.geom_xpos[g]]
    v = pts[0] - d.xanchor[j]
    if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE:
        v = v - v.dot(d.xaxis[j]) * d.xaxis[j]
    return float(np.linalg.norm(v) + sum(np.linalg.norm(b - a) for a, b in zip(pts, pts[1:])) + m.geom_rbound[g])


class Gate:
    """The pairs of m and their gating state (arrays the kernel updates: `update`)."""

    def __init__(self, m: mujoco.MjModel, d: mujoco.MjData):
        self.m, self.d = m, d
        np_ = m.npair
        g1, g2 = m.pair_geom1.astype(np.int64), m.pair_geom2.astype(np.int64)
        geoms = sorted(set(g1.tolist()) | set(g2.tolist()))
        slot = {g: k for k, g in enumerate(geoms)}
        rows, cols, vals = [], [], []  # D_g = Σ R_jg · turn_j + Σ shift_j (a slide's turn is 0, its shift Δq)
        d0 = mujoco.MjData(m)
        mujoco.mj_kinematics(m, d0)  # the reaches' configuration (any one: qpos0)
        for k, g in enumerate(geoms):
            for j in _joints(m, int(m.geom_bodyid[g])):
                rows.append(k), cols.append(j), vals.append(reach(m, d0, j, g))
        order = np.argsort(rows, kind="stable")
        self.gr = np.searchsorted(np.array(rows)[order], np.arange(len(geoms) + 1)).astype(np.int64)
        self.gj, self.gv = np.array(cols, np.int64)[order], np.array(vals)[order]
        self.geom = np.array(geoms, np.int64)
        self.p1 = np.array([slot[g] for g in g1.tolist()], np.int64)
        self.p2 = np.array([slot[g] for g in g2.tolist()], np.int64)
        self.pg = np.stack([g1, g2], 1)
        self.margin0 = m.pair_margin.copy()
        self.thr = m.pair_margin + m.pair_gap + SLACK
        self.shut = -(m.geom_rbound[g1] + m.geom_rbound[g2])  # the sphere filter's bound 0: dropped
        if (m.geom_rbound[g1] <= 0).any() or (m.geom_rbound[g2] <= 0).any():
            raise ValueError("a declared pair with a plane: the sphere filter does not apply")
        if (m.pair_margin < 0).any():
            raise ValueError("negative pair margins: a model already gated (its own margins are lost)")
        if m.opt.integrator == mujoco.mjtIntegrator.mjINT_RK4:
            raise ValueError("RK4 collides at its stages: configurations the step's Δq does not bound")
        self.jt, self.ja = m.jnt_type.astype(np.int64), m.jnt_qposadr.astype(np.int64)
        self.qprev = d.qpos.copy()
        self.dist, self.acc = np.zeros(np_), np.zeros(np_)
        self.gated, self.due = np.zeros(np_, np.int64), np.zeros(np_, np.int64)  # due: step an open pair is measured
        self.turn, self.shift, self.D = np.zeros(m.njnt), np.zeros(m.njnt), np.zeros(len(geoms))
        self.stats = np.zeros(3, np.int64)  # steps, measurements, pair-steps gated

    def arrays(self) -> tuple:
        m = self.m
        return (m.pair_margin, self.margin0, self.thr, self.shut, self.p1, self.p2, self.pg, self.geom, self.gr,
                self.gj, self.gv, self.jt, self.ja, self.qprev, self.dist, self.acc, self.gated, self.due, self.turn,
                self.shift, self.D, self.stats)

    @staticmethod
    def none() -> tuple:
        """arrays() of no pairs (a kernel without a gate still takes them)."""
        f, i = np.zeros(0), np.zeros(0, np.int64)
        return f, f, f, f, i, i, np.zeros((0, 2), np.int64), i, np.zeros(1, np.int64), i, f, i, i, f, f, f, i, i, f, f, f, np.zeros(3, np.int64)

    def open_all(self) -> None:
        """Every pair back to its margin (a model to be read or changed from outside)."""
        self.m.pair_margin[:] = self.margin0
        self.gated[:] = 0
        self.due[:] = 0
        self.qprev[:] = self.d.qpos  # the poses mj_forward is about to compute: the next measurement's


@numba.njit(cache=True)
def update(m, d, qpos, s, margin, margin0, thr, shut, p1, p2, pg, geom, gr, gj, gv, jt, ja, qprev, dist, acc,
           gated, due, turn, shift, D, stats):
    """Before the collision at qpos (step s): each pair's lower bound brought up to date; a shut one
    whose bound reached its threshold, or an open one due, measured on the geom poses MuJoCo last
    computed, and shut (margin −(rbound1 + rbound2)) or opened (its own margin) by the new bound."""
    for j in range(jt.shape[0]):
        a = ja[j]
        if jt[j] == 3 or jt[j] == 2:  # hinge, slide
            dq = abs(qpos[a] - qprev[a])
            turn[j], shift[j] = (dq, 0.0) if jt[j] == 3 else (0.0, dq)
        else:  # ball (1), free (0): its turn; a free one's shift too
            o = a + 3 if jt[j] == 0 else a
            n1 = math.sqrt(qprev[o] ** 2 + qprev[o + 1] ** 2 + qprev[o + 2] ** 2 + qprev[o + 3] ** 2)
            n2 = math.sqrt(qpos[o] ** 2 + qpos[o + 1] ** 2 + qpos[o + 2] ** 2 + qpos[o + 3] ** 2)
            w1, x1, y1, z1 = qprev[o] / n1, -qprev[o + 1] / n1, -qprev[o + 2] / n1, -qprev[o + 3] / n1
            w2, x2, y2, z2 = qpos[o] / n2, qpos[o + 1] / n2, qpos[o + 2] / n2, qpos[o + 3] / n2
            rw = w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2
            rx = w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2
            ry = w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2
            rz = w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2
            turn[j] = 2.0 * math.atan2(math.sqrt(rx * rx + ry * ry + rz * rz), abs(rw)) * (1 + 1e-12)
            shift[j] = 0.0
            if jt[j] == 0:
                shift[j] = math.sqrt((qpos[a] - qprev[a]) ** 2 + (qpos[a + 1] - qprev[a + 1]) ** 2
                                     + (qpos[a + 2] - qprev[a + 2]) ** 2)
    for k in range(qpos.shape[0]):
        qprev[k] = qpos[k]
    for k in range(geom.shape[0]):
        x = 0.0
        for e in range(gr[k], gr[k + 1]):
            x += turn[gj[e]] * gv[e] + shift[gj[e]]
        D[k] = x
    stats[0] += 1
    for p in range(margin.shape[0]):
        step = D[p1[p]] + D[p2[p]]
        acc[p] += step
        if gated[p]:
            if dist[p] - acc[p] > thr[p]:
                stats[2] += 1
                continue
        elif s < due[p]:
            continue
        dist[p] = _mj_geomDistance(m, d, pg[p, 0], pg[p, 1], DMAX, 0)
        acc[p] = step  # from the poses it was measured on (the last collision's, or newer) to qpos
        stats[1] += 1
        if dist[p] - acc[p] > thr[p] + LIFE * step:  # shut only for LIFE steps at this pace or more
            gated[p], margin[p] = 1, shut[p]
            stats[2] += 1
        else:
            gated[p], margin[p], due[p] = 0, margin0[p], s + RECHECK
