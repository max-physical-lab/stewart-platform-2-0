"""Two-joint clearance tables (web/assets/clearance.npz): for every mesh
pair whose relative DOF is 2 (space/pairs.py) — a leg's bodies two joints
apart, a crank_yoke against the frame, a rod_yoke against the plate, two
legs' cranks (through S) or forks (through P) — the pair's least mesh
distance over cells of its two joint angles, the 2-D version of the joint
tables (space/limits.py).

k's placement in i's frame is C0·Sa(σa·qa)·C1·Sb(σb·qb)·C2: the two
joints' screws (about their CAD axes) between constants, read off each
part's chain from its anchor (S: the frame, P: the plate; space/legkin.py's
product of exponentials, the mounts bolted) with the shared factors
cancelled. A cell of half-width h (rad) about (qa, qb) moves any point of k
relative to i by at most h·Lb (turning b: its distance from b's axis) plus
h·(La + h·Lb) (turning a: from a's axis, after b's turn), so the distance
at its center less that is a lower bound over the cell (mesh distance is
1-Lipschitz in the points). A query box [q ± dq] (the joints' swing over
the error ball, space/error.py slack) whose every cell clears base
certifies the pair over the ball (space/nbclear.py) — a certificate of the
fast mesh test (space/nbprobe.py first), so the mesh test has it too.

Cells split in four (a quadtree over [−π, π)² of the two angles) where
neither all clear nor all short of base, to DEPTH inside the joints'
reachable box (IK samples over BOX, widened by WIDEN), to OUTER outside it.
"""

from __future__ import annotations

import math
import weakref
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from core.rig import zero_placement_of

from . import nbclear
from .drift import _sphere, hull_points
from .legkin import compose
from .pairs import rel_dof

DEPTH = 12  # levels inside the reachable box: cells 2π/2^12 = 0.088° wide
OUTER = 5  # levels outside it (11.25°)
WIDEN = math.radians(5)  # the reachable box past the samples
BOX = np.array([100, 100, 100, 45, 45, 60], float)  # mm, deg: the IK samples' spread around zero
SAMPLES = 4000
CAP = 4.0  # mm: a cell's loss the meshes are asked at (a wider margin costs coal ~10 ms a query)
EPS = 1e-6  # mm: a CLEAR cell's distance above base
SHORT, CLEAR = -1, -2  # leaves: some point of the cell may be closer than base / none is

Frame = tuple[NDArray[np.float64], NDArray[np.float64]]  # (R 3×3, t 3)
Screw = tuple[int, int, int]  # (leg, joint, sign)
Factor = tuple[Literal["S"], int, int, int] | tuple[Literal["C"], NDArray[np.float64], NDArray[np.float64]]
Form = tuple[Frame, Screw, Frame, Screw, Frame]  # C0, Sa, C1, Sb, C2


def _inv(T: Frame) -> Frame:
    return T[0].T, -T[0].T @ T[1]


def chain(place, rig, part, side) -> list[Factor] | None:
    """Part n's placement from its anchor as factors: ('S', leg, joint, sign)
    or ('C', R, t); None where that side cannot express it."""
    s, M = part["slot"], rig["legs"]
    if side == "S":
        if s == 0:
            return []
        if 2 <= s < 38 and (s - 2) % 6 < 5:
            leg, k = divmod(s - 2, 6)
            return [("S", leg, j, 1) for j in range(k + 1)]
        return None
    if s == 1:
        h = zero_placement_of(rig)
        return [("C", np.array(h["R"], float).reshape(3, 3), np.array(h["t"], float))]
    if 2 <= s < 38:
        leg, k = divmod(s - 2, 6)
        m = M[leg]["mount"]
        return [
            ("C", np.array(m["R"], float).reshape(3, 3), np.array(m["t"], float)),
            *(("S", leg, j, -1) for j in range(5, k, -1)),
        ]
    return None


def _reduce(factors: list[Factor]) -> list[Factor]:
    out: list[Factor] = []
    for f in factors:
        last = out[-1] if out else None
        if last and f[0] == "S" and last[0] == "S" and f[1:3] == last[1:3] and f[3] == -last[3]:
            out.pop()
        elif last and f[0] == "C" and last[0] == "C":
            out.pop()
            R, t = compose(last[1:], f[1:])
            if not (np.abs(R - np.eye(3)).max() < 1e-12 and np.abs(t).max() < 1e-9):
                out.append(("C", R, t))
        else:
            out.append(f)
    return out


def relative(place, rig, a, b) -> Form | None:
    """k's placement in i's frame as [C0, Sa, C1, Sb, C2] (C: (R, t); S: (leg, joint, sign)),
    or None where no side gives exactly two joints."""
    for side in ("S", "P"):
        La, Lb = chain(place, rig, a, side), chain(place, rig, b, side)
        if La is None or Lb is None:
            continue
        inv: list[Factor] = [("S", f[1], f[2], -f[3]) if f[0] == "S" else ("C", *_inv(f[1:])) for f in reversed(La)]
        red = _reduce(inv + Lb)
        S = [n for n, f in enumerate(red) if f[0] == "S"]
        if len(S) != 2 or red[S[0]][1:3] == red[S[1]][1:3]:
            continue
        return (
            _const(red[: S[0]]),
            _screw(red[S[0]]),
            _const(red[S[0] + 1 : S[1]]),
            _screw(red[S[1]]),
            _const(red[S[1] + 1 :]),
        )
    return None


def _screw(f: Factor) -> Screw:
    assert f[0] == "S"
    return f[1:]


def _const(fs: list[Factor]) -> Frame:
    T: Frame = (np.eye(3), np.zeros(3))
    for f in fs:
        assert f[0] == "C"
        T = compose(T, f[1:])
    return T


def _contiguous(T: Frame) -> Frame:
    return np.ascontiguousarray(T[0], float), np.ascontiguousarray(T[1], float)


class Spec:
    """One table's pair: its placement form, its Lipschitz data, its base."""

    def __init__(self, rig, n, form: Form, hull, base, spheres):
        self.n, self.base = n, base
        (self.ci, self.ri), (self.ck, self.rk) = spheres
        self.C0, (la, ja, sa), self.C1, (lb, jb, sb), self.C2 = form
        J = rig["legs"]
        self.a, self.b = (la, ja), (lb, jb)
        self.sa, self.sb = sa, sb
        self.pa, self.wa = (np.array(J[la]["joints"][ja][k], float) for k in ("point", "dir"))
        self.pb, self.wb = (np.array(J[lb]["joints"][jb][k], float) for k in ("point", "dir"))
        self.wa, self.wb = self.wa / np.linalg.norm(self.wa), self.wb / np.linalg.norm(self.wb)
        self.X = hull @ self.C2[0].T + self.C2[1]  # k's hull in Sb's frame
        self.Lb = float(_axis_dist(self.X, self.pb, self.wb).max())
        self.C0, self.C1, self.C2 = _contiguous(self.C0), _contiguous(self.C1), _contiguous(self.C2)
        self._scratch = (np.empty((3, 3)), np.empty((3, 3)), np.empty((3, 3)))

    def T(self, qa, qb) -> Frame:
        R, t = np.empty((3, 3)), np.empty(3)
        nbclear.place(
            *self.C0,
            self.pa,
            self.wa,
            float(self.sa),
            float(qa),
            *self.C1,
            self.pb,
            self.wb,
            float(self.sb),
            float(qb),
            *self.C2,
            *self._scratch,
            R,
            t,
        )
        return R, t

    def La(self, qb):
        return nbclear.radius(
            self.X, self.pb, self.wb, float(self.sb), float(qb), *self.C1, self.pa, self.wa, self._scratch[0]
        )


def _axis_dist(X, p, w):
    v = X - p
    return np.linalg.norm(v - np.outer(v @ w, w), axis=1)


def specs(C, margin):
    """Every meshed pair of relative DOF 2 with its Spec (C: a Collider)."""
    rig, place, out = C.rig, C.placement, []
    for n, (i, k, kind, joint, partner) in enumerate(C.pairs):
        if kind == "mount-mount" or joint >= 0 or partner:
            continue
        A, B = C.parts[i], C.parts[k]
        if rel_dof(A["m"], B["m"], rig) != 2:
            continue
        form = relative(place, rig, A, B)
        if form is None:
            continue
        out.append(
            Spec(rig, n, form, hull_points(B["V"]), float(C.bases(margin)[n]), (_sphere(A["V"]), _sphere(B["V"])))
        )
    return out


def reach_box(rig, seed=0):
    """Per joint (6×6 rad, lo and hi) the angles IK samples reach in BOX, widened by WIDEN (clipped to ±π)."""
    from .tracked_platform import Platform

    P = Platform(rig)
    rng = np.random.default_rng(seed)
    poses = rng.uniform(-1, 1, (SAMPLES, 6)) * BOX
    s0, q = P.save(), [P.last_q()]
    for x in poses:
        P.restore(s0)
        r = P.solve(x)
        if r.ok:
            q.append(r.q)
    q = np.array(q)
    return np.maximum(q.min(0) - WIDEN, -math.pi), np.minimum(q.max(0) + WIDEN, math.pi)


_BVHS: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # collider -> part -> its coal BVH (a build makes ~8 ms a part, once)


def _coal_bvh(coal, C, n):
    d = _BVHS.setdefault(C, {})
    if n not in d:
        m = d[n] = coal.BVHModelOBBRSS()
        V, F = C.parts[n]["V"], C.parts[n]["F"]
        m.beginModel(len(F), len(V))
        m.addVertices(V)
        m.addTriangles(F)
        m.endModel()
    return d[n]


def build(C, spec: Spec, inner):
    """One pair's quadtree -> (child int32 per node: SHORT, CLEAR or its
    first child's index (four in a row), boolean queries made). A cell is
    CLEAR when its two parts' spheres, or (at a loss up to CAP, or on its
    last level) the meshes at its center, are base + its loss apart; it is
    SHORT on its last level, or where its center and corners are all short
    of base (a guess: a cell left SHORT only costs a fallback). Four leaves
    alike merge. inner: (lo_a, hi_a, lo_b, hi_b) rad, where cells split
    down to DEPTH (elsewhere OUTER)."""
    import coal  # lazy: the tables are built offline on coal's OBBRSS distances (their signature names its version); the runtime never loads it

    i, k = C.pairs[spec.n][:2]
    bi, bk, b = _coal_bvh(coal, C, i), _coal_bvh(coal, C, k), spec.base
    identity, request, result = (
        coal.Transform3s(np.eye(3), np.zeros(3)),
        coal.CollisionRequest(),
        coal.CollisionResult(),
    )

    def within(R, t, margin) -> bool:
        request.security_margin, request.num_max_contacts, request.enable_contact = margin, 1, False
        result.clear()
        coal.collide(bi, identity, bk, coal.Transform3s(R, t), request, result)
        return result.isCollision()

    g, short, queries = 2 * math.pi / 2**DEPTH, {}, [0]

    def ask(qa, qb, margin):
        queries[0] += 1
        return within(*spec.T(qa, qb), margin)

    def bad(ia, ib):  # a grid point short of base
        if (ia, ib) not in short:
            short[ia, ib] = ask(-math.pi + ia * g, -math.pi + ib * g, b)
        return short[ia, ib]

    child = [SHORT]
    stack = [(0, 0, 0, 0)]  # node, low corner on the finest grid, depth
    while stack:
        node, ia, ib, depth = stack.pop()
        n = 2 ** (DEPTH - depth)  # the cell's width in grid steps
        h = n * g / 2
        qa, qb = -math.pi + (ia + n / 2) * g, -math.pi + (ib + n / 2) * g
        a0, b0 = -math.pi + ia * g, -math.pi + ib * g
        inside = not (a0 + 2 * h < inner[0] or a0 > inner[1] or b0 + 2 * h < inner[2] or b0 > inner[3])
        last = depth >= (DEPTH if inside else OUTER)
        loss = h * (spec.La(qb) + h * spec.Lb) + h * spec.Lb
        R, t = spec.T(qa, qb)
        if (
            np.linalg.norm(spec.ci - R @ spec.ck - t) - spec.ri - spec.rk - loss > b + EPS
            or (loss <= CAP or last)
            and not ask(qa, qb, b + loss + EPS)
        ):
            child[node] = CLEAR
            continue
        if last or all(bad(ia + x, ib + y) for x, y in ((n // 2, n // 2), (0, 0), (0, n), (n, 0), (n, n))):
            continue
        child[node] = len(child)
        for da in (0, 1):
            for db in (0, 1):
                stack.append((len(child), ia + da * n // 2, ib + db * n // 2, depth + 1))
                child.append(SHORT)
    return _merge(child), queries[0]


def _merge(child) -> np.ndarray:
    """Four leaves alike become one; renumbered depth first."""
    kind = list(child)
    for n in range(len(child) - 1, -1, -1):  # children follow their parent
        c = child[n]
        if c >= 0 and kind[c] < 0 and kind[c] == kind[c + 1] == kind[c + 2] == kind[c + 3]:
            kind[n] = kind[c]
    out, stack = [0], [(0, 0)]
    while stack:
        n, at = stack.pop()
        if kind[n] < 0:
            out[at] = kind[n]
            continue
        out[at] = len(out)
        out += [0] * 4
        stack += [(child[n] + j, out[at] + j) for j in range(4)]
    return np.array(out, np.int32)
