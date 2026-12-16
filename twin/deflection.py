"""The collision meshes (web/assets/collision.npz): every colliding part
tessellated at the coarsest of COLLIDE, COLLIDE/2, … (twin/tessellation.py)
whose measured slack is within SLACK_MAX, with how far each triangle may be from the
true surface it stands for (its slack). A part's true distance to another
is at least the least, over triangle pairs, of their distance less both
triangles' slack, so a clearance kept on the meshes at margin + their
slack holds between the true surfaces (space/collide.py).

A triangle's slack bounds how far the true points it covers can lie from
it. It is measured against the same solid tessellated far finer (FINE: its
nodes lie on the true surface, its boundary nodes on the true edges, so a
chord's bulge past it is sampled too) and proved past the samples:

  every true point x of a face lies within S_t of some collision triangle t
  of that face.

(i) x lies within δ = 2·max(FINE, the fine face's recorded deflection) + the
face's tolerance of a point p of a fine triangle Φ — the one measured
assumption: OCCT records the deflection at its own sample points
(Poly_Triangulation::Deflection: B-spline faces exceed the requested value,
and on a small cylinder at the angular limit it misses a third of the true
0.0049 mm), so it is doubled, and tests/test_deflection.py samples it.
(ii) Φ is cut by planes into convex leaves σ, which together are Φ
(twin/nbpieces.py: each cut's two sides share the cut points; their
rounding moves a leaf by ~1e-16 mm, under every margin), each assigned one
collision triangle t_σ with b_σ = max over σ's vertices v of d(v, t_σ).
d(·, t) is convex (the distance to a convex set) and σ is its vertices'
hull, so d(p, t_σ) ≤ b_σ for every p ∈ σ, whatever the other triangles do
(the distance to their union is not convex: a fine triangle whose nodes
are nearest to different triangles is why the cuts exist).
(iii) S_t ≥ b_σ + δ for every leaf assigned to t, so d(x, t_σ) ≤
|x − p| + d(p, t_σ) ≤ δ + b_σ ≤ S_t. ∎

The cuts only tighten b_σ (any cut is sound): the loosest leaf is cut
until each b_σ is within TAU of Φ's farthest node or of σ's own vertices'
distances (no leaf holding them bounds less), along the plane that parts
the two triangles involved (h/cos(½ fold) from both at height h over the
fold), DEPTH cuts down a branch and LEAVES leaves at most.
The slack starts at the recorded deflection + tolerance on a curved face,
the tolerance on a plane. A part past SLACK_MAX is tessellated at half the
deflection, down to 0.0025 mm (still coarser than the FINE samples), and refused if still past it.
tests/test_deflection.py checks the covering with another tessellation's
nodes and random points inside its triangles.

The render meshes (model GLB, CHORD) are for the page; the space decides on
these (slack ≤ SLACK_MAX against the render meshes' 0.112 on B-spline faces;
a pair is decided at its two parts' slack, space/collide.py pslack).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from .nbcover import nearest
from .nbpieces import pieces
from .tessellation import CERT, COLLIDE, SLACK_MAX, collision_stamp, content_key

LEANER = 0.5  # a certificate kept only under this share of its collision mesh's triangles (else: itself)
ANGLE = 0.35  # rad: the mesher's angular deflection (twin/glb.py's)
FINE, FINE_ANGLE = 0.002, 0.1  # mm, rad: the tessellation whose nodes sample the true surface
TAU, DEPTH, LEAVES = FINE / 4, 20, 256  # mm a leaf's bound may keep past its floor; cuts down a branch; leaves


def _faces(shape):
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        yield TopoDS.Face(ex.Current())
        ex.Next()


def _uv(face) -> tuple:
    return BRepTools.UVBounds_s(face)


def _nodes(face) -> tuple | None:
    """A meshed face's (X nodes in the shape's coordinates, T triangles 0-based, its
    recorded deflection, its Location mirrors), or None."""
    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, loc)
    if tri is None:
        return None
    trsf = loc.Transformation()
    X = np.array([(p.X(), p.Y(), p.Z()) for p in (tri.Node(i).Transformed(trsf) for i in range(1, tri.NbNodes() + 1))])
    T = np.array([tri.Triangle(j).Get() for j in range(1, tri.NbTriangles() + 1)], np.int64) - 1
    return X, T, tri.Deflection(), trsf.IsNegative()


def _spheres(W) -> tuple[np.ndarray, np.ndarray]:
    c = W.mean(1)
    return c, np.linalg.norm(W - c[:, None], axis=2).max(1)


def covered(X, T, Y) -> tuple[np.ndarray, np.ndarray]:
    """Each true point Y's nearest triangle (X[T]) and its distance (twin/nbcover.py)."""
    W = np.ascontiguousarray(X[T], float)
    tri, dist = np.empty(len(Y), np.int64), np.empty(len(Y))
    nearest(np.ascontiguousarray(Y, float), W, *_spheres(W), tri, dist)
    return tri, dist


def fine_bound(X, T, Y, Tf, stats=None) -> np.ndarray:
    """The farthest any point of the fine triangles Y[Tf] lies from each collision
    triangle X[T] it is assigned to (-inf: none), by twin/nbpieces.py's leaves: the
    nodes' nearest triangles, then each fine triangle cut until a single triangle's
    convex bound holds on each leaf. stats (4 floats): nbpieces.pieces's counts, added."""
    W = np.ascontiguousarray(X[T], float)
    c, r = _spheres(W)
    Y = np.ascontiguousarray(Y, float)
    ty, dy = np.empty(len(Y), np.int64), np.empty(len(Y))
    nearest(Y, W, c, r, ty, dy)
    n = np.cross(W[:, 1] - W[:, 0], W[:, 2] - W[:, 0])
    a = np.linalg.norm(n, axis=1)
    n = np.where(a[:, None] > 0, n / np.where(a > 0, a, 1)[:, None], 0.0)
    order = np.argsort(T.ravel(), kind="stable")
    vstart = np.searchsorted(T.ravel()[order], np.arange(len(X) + 1))
    worst = np.full(len(T), -np.inf)
    st = np.zeros(4)
    pieces(
        np.ascontiguousarray(X, float),
        np.ascontiguousarray(T, np.int64),
        W,
        n,
        c,
        vstart,
        (order // 3).astype(np.int64),
        Y,
        np.ascontiguousarray(Tf, np.int64).reshape(-1, 3),
        ty,
        dy,
        TAU,
        DEPTH,
        LEAVES,
        worst,
        st,
    )
    alone = np.setdiff1d(np.arange(len(Y)), Tf)  # a node no fine triangle has: its own distance
    np.maximum.at(worst, ty[alone], dy[alone])
    if stats is not None:
        stats[:3] += st[:3]
        stats[3] = max(stats[3], st[3])
    return worst


def face_slack(shape, fine=None, stats=None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """A meshed shape's triangles -> (V n×3 in the shape's coordinates, F m×3,
    S m slacks, mm, R m: on a reversed face, its nodes in the surface's order,
    inward), face by face (a face's nodes are its own: none shared).
    fine: the same shape tessellated at FINE (its nodes lie on the true
    surface); None: OCCT's recorded deflections only (no measurement)."""
    Vs, Fs, Ss, Rs, base = [], [], [], [], 0
    finer = _faces(fine) if fine is not None else None
    for f in _faces(shape):
        g = next(finer) if finer is not None else None
        if g is not None and (
            BRepAdaptor_Surface(g).GetType() != BRepAdaptor_Surface(f).GetType()
            or not np.allclose(_uv(g), _uv(f), atol=1e-9)
        ):  # copies of one solid, in order
            raise ValueError("deflection: the fine tessellation's faces are not the shape's, in order")
        got = _nodes(f)
        if got is None:
            continue
        X, T, rec, mirrored = got
        tol = BRep_Tool.Tolerance_s(f)
        s = np.full(len(T), tol if BRepAdaptor_Surface(f).GetType() == GeomAbs_Plane else rec + tol)
        y = _nodes(g) if g is not None else None
        if y is not None and len(T):
            # proof (module docstring): a true point lies within the fine mesh's deflection (twice what
            # OCCT recorded: it is sampled too) and the face's tolerance of a fine triangle's point
            worst = fine_bound(X, T, y[0], y[1], stats)
            s = np.maximum(s, worst + 2 * max(FINE, y[2]) + tol)
        Vs.append(X)
        Fs.append(T + base)
        Ss.append(s)
        Rs.append(np.full(len(T), (f.Orientation() == TopAbs_REVERSED) != mirrored))  # as RWMesh_FaceIterator
        base += len(X)
    if finer is not None and next(finer, None) is not None:
        raise ValueError("deflection: the fine tessellation has other faces")
    if not Vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros(0), np.zeros(0, bool)
    return np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Ss), np.concatenate(Rs)


def meshed(solid, tol: float = COLLIDE, angle: float = ANGLE):
    """A copy of solid tessellated at tol (the render mesh on the solid itself is left as it is)."""
    c = BRepBuilderAPI_Copy(solid).Shape()
    BRepTools.Clean_s(c)
    BRepMesh_IncrementalMesh(c, tol, False, angle, True)
    return c


def fine_mesh(solid):
    """The solid tessellated at FINE, its angle halved (to FINE_ANGLE/4) while a face records more than
    4·FINE (face_slack pays twice it: 0.016 mm, 40 % of SLACK_MAX). OCCT's torus mesher gets worse at 0.1 rad
    than at 0.35: the camera board's r 0.1 mm tori record 0.0142 mm against 0.0025 (chords measured 0.0139),
    0.0006 at 0.05. The other parts' worst is 0.0061 (cones at the angle limit): they keep FINE_ANGLE."""
    angle = FINE_ANGLE
    while True:
        fine = meshed(solid, FINE, angle)
        tris = (BRep_Tool.Triangulation_s(f, TopLoc_Location()) for f in _faces(fine))
        if max((t.Deflection() for t in tris if t is not None), default=0.0) <= 4 * FINE or angle <= FINE_ANGLE / 4:
            return fine
        angle /= 2


def collision_mesh(solid, tol: float = COLLIDE) -> tuple:
    """A solid's collision mesh (V, F, S, R: face_slack; the deflection it was tessellated at; the FINE
    tessellation its slack was measured against); a part past SLACK_MAX tessellated again at half the
    deflection (a B-spline face's true bulge outruns the requested value)."""
    fine = fine_mesh(solid)
    while True:
        V, F, S, R = face_slack(meshed(solid, tol), fine)
        # the samples stay finer than the mesh: down to 0.0025 (cad/arm.step's housing: OCCT records 0.044 mm on its
        # r 1 mm 45° chamfer cone at 0.005, 0.0315 at 0.0025, while the fine nodes bound it at 0.003; docs/pitfalls.md)
        if not len(S) or S.max() <= SLACK_MAX or tol / 2 < FINE:
            return V, F, S, R, tol, fine
        tol /= 2


def certificate(solid, fine, dev: float, n: int) -> tuple:
    """The part's certificate mesh (V, F at CERT: the probe's fast hulls and trees, space/drift.py) and
    eps: how far any point of the collision mesh lies from it — dev (how far the collision mesh lies from
    the true surface: its largest slack, which is at least each curved face's recorded chord deviation)
    plus the certificate's own slack, measured as the collision mesh's is (face_slack against the FINE
    tessellation; a face the coarse mesh leaves bare, its true points against the whole part). Empty
    when it would keep more than LEANER of the collision mesh's n triangles: the part certifies on its
    own collision mesh, at eps 0 (space/scene.py), cheaper than eps on a mesh hardly smaller."""
    coarse = meshed(solid, CERT, ANGLE)
    if sum(len(y[1]) for y in map(_nodes, _faces(coarse)) if y is not None) > LEANER * n:  # before face_slack
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), 0.0
    V, F, S, _ = face_slack(coarse, fine)
    if not len(F):
        return V, F, 0.0
    worst = float(S.max())
    for f, g in zip(_faces(coarse), _faces(fine), strict=True):  # face_slack checked the pairing
        y = _nodes(g)
        if y is not None and len(y[1]) and ((got := _nodes(f)) is None or not len(got[1])):
            worst = max(
                worst, float(fine_bound(V, F, y[0], y[1]).max()) + 2 * max(FINE, y[2]) + BRep_Tool.Tolerance_s(f)
            )
    return V, F, worst + dev


def collision_arrays(parts) -> dict:
    """The colliding parts' collision meshes, as collision.npz holds them (but
    the stamp and key): ids, voff, foff (each part's spans), V (float64, CAD
    mm), F (int64, each part's own vertices), S (mm per triangle), reversed
    (per triangle: on a reversed face, space/scene.py turns it); the
    certificates' cvoff, cfoff, cV, cF and eps (per part). Refuses a slack
    past SLACK_MAX."""
    ids, Vs, Fs, Ss, Rs, cVs, cFs, eps = [], [], [], [], [], [], [], []
    for p in parts:
        V, F, S, R, _, fine = collision_mesh(p.solid.wrapped)
        if len(S) and S.max() > SLACK_MAX:
            raise ValueError(
                f"{p.id}: a collision triangle {S.max():.4f} mm off its surface, past SLACK_MAX "
                f"{SLACK_MAX} (twin/tessellation.py): tessellate finer or raise it"
            )
        cV, cF, e = certificate(p.solid.wrapped, fine, float(S.max(initial=0.0)), len(F))
        ids.append(p.id)
        Vs.append(V)
        Fs.append(F)
        Ss.append(S)
        Rs.append(R)
        cVs.append(cV)
        cFs.append(cF)
        eps.append(e)
    span = lambda xs: np.cumsum([0] + [len(x) for x in xs])
    return {
        "ids": np.array(ids),
        "voff": span(Vs),
        "foff": span(Fs),
        "V": np.concatenate(Vs),
        "F": np.concatenate(Fs),
        "S": np.concatenate(Ss),
        "reversed": np.concatenate(Rs),
        "cvoff": span(cVs),
        "cfoff": span(cFs),
        "cV": np.concatenate(cVs),
        "cF": np.concatenate(cFs),
        "eps": np.array(eps),
    }


def colliding(parts, catalog: dict) -> list:
    """The parts the space tests (catalog entries without collide: false; the others are enclosed)."""
    return [p for p in parts if catalog["parts"][p.id].get("collide", True) is not False]


def detached(parts) -> list:
    """The parts' shapes copied (no triangulation: BRepBuilderAPI_Copy's default, which collision_mesh copies again), so the
    copies are the same whenever they are made and outlive any later meshing of the parts (twin/build.py runs
    collision_arrays on them in a thread, beside the mesh and export stages)."""
    return [
        SimpleNamespace(id=p.id, solid=SimpleNamespace(wrapped=BRepBuilderAPI_Copy(p.solid.wrapped).Shape()))
        for p in parts
    ]


def save_collision(a: dict, out, glb, key: str | None = None) -> dict:
    """collision.npz from collision_arrays' arrays `a`, its stamp (glb: the build's model GLB, twin/tessellation.py
    collision_stamp) and key (content_key; twin/restamp.py passes the one the tables were signed with) -> {triangles, zero (share of
    slack-free triangles), max, eps (the certificates' largest)}."""
    S = a["S"]
    np.savez_compressed(out, stamp=np.array(collision_stamp(glb)), key=np.array(key or content_key(a)), **a)
    return {"triangles": len(S), "zero": float(np.mean(S < 1e-6)), "max": float(S.max()), "eps": float(a["eps"].max())}
