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

A pair's own frame. A joint above both geoms (a leg's crank, yoke and rod
joints for its rod yoke and its mount) moves the two together, rigidly: it
cannot change their distance. In the frame of the deepest body the two
chains share, the pair's poses are functions of the joints below it alone,
and the argument above holds there with the chains cut at that body: a pair
falls by at most the sum over the joints the two do not share (`items`: a
geom with its chain cut, one per cut a pair needs). Its renewal from the
poses reads the one geom's pose in the other's frame, R1ᵀ(x2 − x1), R1ᵀR2
(`moved_rel`), for the same reason. The twelve rod yoke / mount pairs, 3.8 mm
apart, were otherwise open whenever the cranks swung (a ball's impact, a
heave): their bound carried the crank's turn twice.

The gate. While that lower bound exceeds the pair's margin + gap + SLACK
(the distance's tolerance), the pair's margin is set to −(rbound1 + rbound2):
MuJoCo's own bounding-sphere filter, distance² > (rbound1 + rbound2 +
margin)², then drops it before its narrowphase, as it drops pairs whose
spheres are apart. Once the bound falls to the threshold it is renewed from
the geoms' own motion: the sum adds up the path (a plate heaving back and
forth spends its bound on every stroke, each hinge of a leg's chain on top),
while a geom's points moved from the pose it was measured on (kept with the
distance) to the one MuJoCo last computed by at most |Δcentre| +
rbound·‖ΔR‖₂ (`moved`: two poses subtracted, against a measurement's
0.7–1.1 µs); that plus this step's D bounds the fall again. Only when that too reaches the
threshold is the pair measured again (or opened: its margin restored). A
measured pair is shut only if its bound stays above the threshold for LIFE
more steps at this step's pace: while the plate moves fast a pair barely
apart would otherwise be measured again every step or two (a measurement
costs about what its narrowphase does), so it is left open for RECHECK
steps instead. A gated pair is one the narrowphase would find no contact
for, so the contacts, and everything after, are the same (tests/test_gate.py:
bit for bit against the ungated plant through falls with contacts and
through fast heaves).
"""

from __future__ import annotations

from itertools import pairwise

import math

import llvmlite.binding as llvm
import mujoco
import numba
import numpy as np
from numba import types

from source.jitcache import fresh

from plant.mjlib import LIBMUJOCO

fresh(__file__)
llvm.load_library_permanently(LIBMUJOCO)
_ptr = types.uintp
_mj_geomDistance = types.ExternalFunction(
    "mj_geomDistance", types.float64(_ptr, _ptr, types.intc, types.intc, types.float64, _ptr)
)

SLACK = 1e-5  # m: above the distance's own tolerance (GJK at ccd_tolerance 1e-6)
DMAX = 1.0  # m: mj_geomDistance's cut (a pair farther apart reads as this)
RECHECK = 20  # steps before an open pair (too close to gate) is measured again
LIFE = 5  # steps at the current pace a pair must stay provably apart to be shut (else it opens for RECHECK)


def joints(m: mujoco.MjModel, b: int) -> list[int]:
    """The joints that move body b, root first (a body's own in MuJoCo's order)."""
    bodies = []
    while b > 0:
        bodies.append(b)
        b = int(m.body_parentid[b])
    return [k for c in reversed(bodies) for k in range(m.body_jntadr[c], m.body_jntadr[c] + m.body_jntnum[c])]


def reach(m: mujoco.MjModel, d: mujoco.MjData, j: int, g: int) -> float:
    """R_jg: the most any point of geom g can be from joint j's axis (a hinge) or anchor (a ball, a free
    body's origin), at any configuration (d: m's kinematics at any one)."""
    js = joints(m, int(m.geom_bodyid[g]))
    if j not in js:
        raise ValueError(f"geom {g} is not below joint {j}")
    below = js[js.index(j) + 1 :]
    if m.jnt_type[j] != mujoco.mjtJoint.mjJNT_SLIDE and (m.jnt_type[below] == mujoco.mjtJoint.mjJNT_SLIDE).any():
        raise ValueError(f"a slide between joint {j} and geom {g}: their distance is not fixed")
    pts = [d.xanchor[k] for k in below] + [d.geom_xpos[g]]
    v = pts[0] - d.xanchor[j]
    if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE:
        v = v - v.dot(d.xaxis[j]) * d.xaxis[j]
    return float(np.linalg.norm(v) + sum(np.linalg.norm(b - a) for a, b in pairwise(pts)) + m.geom_rbound[g])


class Gate:
    """The pairs of m and their gating state (arrays the kernel updates: `update`)."""

    def __init__(self, m: mujoco.MjModel, d: mujoco.MjData):
        self.m, self.d = m, d
        np_ = m.npair
        g1, g2 = m.pair_geom1.astype(np.int64), m.pair_geom2.astype(np.int64)
        chain = {g: joints(m, int(m.geom_bodyid[g])) for g in set(g1.tolist()) | set(g2.tolist())}
        self.items = [(g, 0) for g in sorted(chain)]  # (geom, cut): its chain below its first `cut` joints
        slot = {it: k for k, it in enumerate(self.items)}  # the whole chains first, one per geom, in geom order

        def item(g: int, cut: int) -> int:
            if (g, cut) not in slot:
                slot[g, cut] = len(self.items)
                self.items.append((g, cut))
            return slot[g, cut]

        p1, p2, frame = [], [], []
        for a, b in zip(g1.tolist(), g2.tolist(), strict=True):
            cut = next(
                (i for i, (x, y) in enumerate(zip(chain[a], chain[b], strict=False)) if x != y),
                min(len(chain[a]), len(chain[b])),
            )  # the joints above both: the shared prefix
            p1.append(item(a, cut))
            p2.append(item(b, cut))
            # 0: world poses; 1: geom 2's pose in geom 1's frame; 2: the other way (the smaller bounding radius turns)
            frame.append(0 if cut == 0 else 1 if m.geom_rbound[b] <= m.geom_rbound[a] else 2)
        rows, cols, vals = [], [], []  # D_k = Σ R_jg · turn_j + Σ shift_j (a slide's turn is 0, its shift Δq)
        d0 = mujoco.MjData(m)
        mujoco.mj_kinematics(m, d0)  # the reaches' configuration (any one: qpos0)
        for k, (g, cut) in enumerate(self.items):
            for j in chain[g][cut:]:
                rows.append(k)
                cols.append(j)
                vals.append(reach(m, d0, j, g))
        order = np.argsort(rows, kind="stable")
        self.gr = np.searchsorted(np.array(rows)[order], np.arange(len(self.items) + 1)).astype(np.int64)
        self.gj, self.gv = np.array(cols, np.int64)[order], np.array(vals)[order]
        self.geom = np.array([g for g, _ in self.items], np.int64)
        self.p1, self.p2 = np.array(p1, np.int64), np.array(p2, np.int64)
        self.pg = np.stack([g1, g2, np.array(frame, np.int64)], 1)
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
        self.dist, self.acc = (
            np.zeros((np_, 25)),
            np.zeros(np_),
        )  # dist: the distance, then the poses it was measured on
        self.gated, self.due = np.zeros(np_, np.int64), np.zeros(np_, np.int64)  # due: step an open pair is measured
        self.turn, self.shift, self.D = np.zeros(m.njnt), np.zeros(m.njnt), np.zeros(len(self.items))
        self.stats = np.zeros(4, np.int64)  # steps, measurements, pair-steps gated, bounds renewed from the poses

    def arrays(self) -> tuple:
        """The kernel's arguments (`update`; geoms: their ids, then the views of m and d it reads their
        poses and bounding radii from: made again where d is another, plant/stepbind.py `_bind`)."""
        m, d = self.m, self.d
        geoms = (self.geom, d.geom_xpos, d.geom_xmat, m.geom_rbound)
        return (
            m.pair_margin,
            self.margin0,
            self.thr,
            self.shut,
            self.p1,
            self.p2,
            self.pg,
            geoms,
            self.gr,
            self.gj,
            self.gv,
            self.jt,
            self.ja,
            self.qprev,
            self.dist,
            self.acc,
            self.gated,
            self.due,
            self.turn,
            self.shift,
            self.D,
            self.stats,
        )

    @staticmethod
    def none() -> tuple:
        """arrays() of no pairs (a kernel without a gate still takes them)."""
        f, i = np.zeros(0), np.zeros(0, np.int64)
        geoms = (i, np.zeros((0, 3)), np.zeros((0, 9)), f)
        return (
            f,
            f,
            f,
            f,
            i,
            i,
            np.zeros((0, 3), np.int64),
            geoms,
            np.zeros(1, np.int64),
            i,
            f,
            i,
            i,
            f,
            np.zeros((0, 25)),
            f,
            i,
            i,
            f,
            f,
            f,
            np.zeros(4, np.int64),
        )

    def open_all(self) -> None:
        """Every pair back to its margin (a model to be read or changed from outside)."""
        self.m.pair_margin[:] = self.margin0
        self.gated[:] = 0
        self.due[:] = 0
        self.qprev[:] = self.d.qpos  # the poses mj_forward is about to compute: the next measurement's


@numba.njit(inline="always")
def moved(gx, gR, rb, g, dist, p, o):
    """The farthest a point of geom g has moved from its pose in dist[p, o:o + 12] to its pose in gx,
    gR: |Δx| + rbound·‖ΔR‖₂ (‖ΔR‖₂ = ‖ΔR‖_F/√2 for two rotations), its rounding up."""
    c = 0.0
    for i in range(3):
        e = gx[g, i] - dist[p, o + i]
        c += e * e
    r = 0.0
    for i in range(9):
        e = gR[g, i] - dist[p, o + 3 + i]
        r += e * e
    return (math.sqrt(c) + rb[g] * math.sqrt(0.5 * r)) * (1 + 1e-9) + 1e-12


@numba.njit(inline="always")
def rel(gx, gR, a, b, i):
    """Entry i of geom b's pose in geom a's frame: i < 3 its centre R_aᵀ(x_b − x_a), else R_aᵀR_b's
    entry i − 3 (row-major; xmat rows: R[k, i] = gR[3k + i])."""
    if i < 3:
        return (
            gR[a, i] * (gx[b, 0] - gx[a, 0])
            + gR[a, 3 + i] * (gx[b, 1] - gx[a, 1])
            + gR[a, 6 + i] * (gx[b, 2] - gx[a, 2])
        )
    r, c = (i - 3) // 3, (i - 3) % 3
    return gR[a, r] * gR[b, c] + gR[a, 3 + r] * gR[b, 3 + c] + gR[a, 6 + r] * gR[b, 6 + c]


@numba.njit(inline="always")
def moved_rel(gx, gR, rb, a, b, dist, p):
    """The farthest a point of geom b has moved in geom a's frame (a fixed in it: their distance falls by
    at most this) from the relative pose in dist[p, 1:13] to the one in gx, gR: `moved` of that pose."""
    c = 0.0
    r = 0.0
    for i in range(12):
        e = rel(gx, gR, a, b, i) - dist[p, 1 + i]
        if i < 3:
            c += e * e
        else:
            r += e * e
    return (math.sqrt(c) + rb[b] * math.sqrt(0.5 * r)) * (1 + 1e-9) + 1e-12


@numba.njit(cache=True)
def update(
    m,
    d,
    qpos,
    s,
    margin,
    margin0,
    thr,
    shut,
    p1,
    p2,
    pg,
    geoms,
    gr,
    gj,
    gv,
    jt,
    ja,
    qprev,
    dist,
    acc,
    gated,
    due,
    turn,
    shift,
    D,
    stats,
):
    """Before the collision at qpos (step s): each pair's lower bound brought up to date; a shut one
    whose bound reached its threshold renewed from its geoms' own motion since it was measured (their
    poses then and the ones MuJoCo last computed, at qprev, plus this step's bound) or else measured, as
    is an open one due, on the poses MuJoCo last computed, and shut (margin −(rbound1 + rbound2)) or
    opened (its own margin) by the new bound."""
    geom, gx, gR, rb = geoms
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
                shift[j] = math.sqrt(
                    (qpos[a] - qprev[a]) ** 2 + (qpos[a + 1] - qprev[a + 1]) ** 2 + (qpos[a + 2] - qprev[a + 2]) ** 2
                )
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
        g1, g2, f = pg[p, 0], pg[p, 1], pg[p, 2]
        ga, gb = (g1, g2) if f == 1 else (g2, g1)  # a pair's own frame: geom gb's pose in geom ga's
        if gated[p]:
            if dist[p, 0] - acc[p] > thr[p]:
                stats[2] += 1
                continue
            if f:
                a = moved_rel(gx, gR, rb, ga, gb, dist, p) + step
            else:
                a = moved(gx, gR, rb, g1, dist, p, 1) + moved(gx, gR, rb, g2, dist, p, 13) + step
            if dist[p, 0] - a > thr[p]:  # the geoms' own motion: the bound path length lost (an oscillation)
                acc[p] = a
                stats[2] += 1
                stats[3] += 1
                continue
        elif s < due[p]:
            continue
        dist[p, 0] = _mj_geomDistance(m, d, g1, g2, DMAX, 0)
        if f:
            for i in range(12):
                dist[p, 1 + i] = rel(gx, gR, ga, gb, i)
        else:
            for i in range(3):
                dist[p, 1 + i], dist[p, 13 + i] = gx[g1, i], gx[g2, i]
            for i in range(9):
                dist[p, 4 + i], dist[p, 16 + i] = gR[g1, i], gR[g2, i]
        acc[p] = step  # from the poses it was measured on (the last collision's, or newer) to qpos
        stats[1] += 1
        if dist[p, 0] - acc[p] > thr[p] + LIFE * step:  # shut only for LIFE steps at this pace or more
            gated[p], margin[p] = 1, shut[p]
            stats[2] += 1
        else:
            gated[p], margin[p], due[p] = 0, margin0[p], s + RECHECK
