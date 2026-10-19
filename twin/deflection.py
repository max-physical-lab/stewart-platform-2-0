"""The collision meshes (web/assets/collision.npz): every part tessellated at
COLLIDE (twin/tessellation.py), with how far each triangle may be from the
true surface it stands for (its slack). A part's true distance to another
is at least the least, over triangle pairs, of their distance less both
triangles' slack, so a clearance kept on the meshes at margin + their
slack holds between the true surfaces (space/collide.py).

A triangle's slack bounds how far the true points it covers can lie from
it. It is measured: the same solid tessellated far finer (FINE: its nodes
lie on the true surface, its boundary nodes on the true edges, so a chord's
bulge past it is sampled too), each fine node assigned to the collision
triangle nearest to it (covered), a triangle's slack the farthest of its
nodes (+ GAP and the fine mesh's own deflection, for the true points
between the samples), a part past SLACK_MAX tessellated finer — on a
curved face at
least the deflection OCCT's mesher recorded for it (Poly_Triangulation::
Deflection, measured at its own sample points: B-spline faces exceed the
requested value, and on a small cylinder at the angular limit it misses a
third of the true 0.0049 mm), plus the face's tolerance. An interior planar
triangle keeps its tolerance (0): its points are the true face's.
tests/test_deflection.py checks the covering with another tessellation's
nodes.

The render meshes (model.glb, CHORD) are for the page; the space decides on
these (finer: ~2.6 M triangles at 0.01 mm against 1.3 M, slack ≤ SLACK_MAX
against the render meshes' 0.112 on B-spline faces).
"""

from __future__ import annotations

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
from .tessellation import CHORD, COLLIDE, SLACK_MAX, collision_stamp, content_key

ANGLE = 0.35  # rad: the mesher's angular deflection (twin/glb.py's)
FINE, FINE_ANGLE = 0.002, 0.1  # mm, rad: the tessellation whose nodes sample the true surface
GAP = 0.1  # a sampled distance's relative margin (face_slack adds twice the fine mesh's deflection)


def _faces(shape):
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        yield TopoDS.Face(ex.Current())
        ex.Next()


def _uv(face) -> tuple:
    return BRepTools.UVBounds_s(face)


def _nodes(face) -> tuple:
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


def covered(X, T, Y) -> tuple[np.ndarray, np.ndarray]:
    """Each true point Y's nearest triangle (X[T]) and its distance (twin/nbcover.py)."""
    W = np.ascontiguousarray(X[T], float)
    c = W.mean(1)
    r = np.linalg.norm(W - c[:, None], axis=2).max(1)
    tri, dist = np.empty(len(Y), np.int64), np.empty(len(Y))
    nearest(np.ascontiguousarray(Y, float), W, c, r, tri, dist)
    return tri, dist


def face_slack(shape, fine=None) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """A meshed shape's triangles -> (V n×3 in the shape's coordinates, F m×3,
    S m slacks, mm, R m: on a reversed face, its nodes in the surface's order,
    inward), face by face (a face's nodes are its own: none shared).
    fine: the same shape tessellated at FINE (its nodes lie on the true
    surface); None: OCCT's recorded deflections only (no measurement)."""
    Vs, Fs, Ss, Rs, base = [], [], [], [], 0
    finer = _faces(fine) if fine is not None else None
    for f in _faces(shape):
        g = next(finer) if finer is not None else None
        if g is not None and (BRepAdaptor_Surface(g).GetType() != BRepAdaptor_Surface(f).GetType()
                              or not np.allclose(_uv(g), _uv(f), atol=1e-9)):  # copies of one solid, in order
            raise ValueError("deflection: the fine tessellation's faces are not the shape's, in order")
        got = _nodes(f)
        if got is None:
            continue
        X, T, rec, mirrored = got
        tol = BRep_Tool.Tolerance_s(f)
        s = np.full(len(T), tol if BRepAdaptor_Surface(f).GetType() == GeomAbs_Plane else rec + tol)
        y = _nodes(g) if g is not None else None
        if y is not None and len(T):
            t, d = covered(X, T, y[0])
            # a true point lies within the fine mesh's deflection (twice what OCCT recorded: it is sampled too)
            # of a fine triangle, whose points lie no farther than its farthest node from that node's triangle
            # (on the surface's side the distance is convex): each node's triangle takes its fine triangles' worst
            far = d[y[1]].max(1) * (1 + GAP) + 2 * max(FINE, y[2]) + tol
            np.maximum.at(s, t[y[1]].ravel(), np.repeat(far, 3))
            np.maximum.at(s, t, d * (1 + GAP) + 2 * max(FINE, y[2]) + tol)  # a node no fine triangle has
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


def collision_mesh(solid, tol: float = COLLIDE) -> tuple:
    """A solid's collision mesh (V, F, S, R: face_slack; the deflection it was tessellated at; the meshed copy),
    its slack measured against a FINE tessellation; a part past SLACK_MAX
    tessellated again at half the deflection (a B-spline face's true bulge
    outruns the requested value)."""
    fine = meshed(solid, FINE, FINE_ANGLE)
    while True:
        shape = meshed(solid, tol)
        V, F, S, R = face_slack(shape, fine)
        if not len(S) or S.max() <= SLACK_MAX or tol / 2 < 2 * FINE:  # the samples stay finer than the mesh
            return V, F, S, R, tol, shape
        tol /= 2


def certificate(solid, shape) -> tuple:
    """The part's certificate mesh (V, F at CHORD: the probe's fast hulls and
    trees, space/drift.py) and eps: how far the collision mesh (shape, meshed)
    lies from it, measured as face_slack measures the true surface (each
    collision node's distance to the nearest certificate triangle of its face,
    + GAP: a collision triangle's points lie no farther than its farthest
    node), a face the coarse mesh left bare against the whole part."""
    coarse = meshed(solid, CHORD, ANGLE)
    Vs, Fs, bare, base, eps = [], [], [], 0, 0.0
    for f, g in zip(_faces(shape), _faces(coarse), strict=True):
        fine, got = _nodes(f), _nodes(g)
        has = fine is not None and len(fine[1])
        if got is None or not len(got[1]):
            if has:
                bare.append(fine[0])
            continue
        X, T = got[0], got[1]
        if has:
            eps = max(eps, float(covered(X, T, fine[0])[1].max()))
        Vs.append(X)
        Fs.append(T + base)
        base += len(X)
    if not Vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), 0.0
    V, F = np.concatenate(Vs), np.concatenate(Fs)
    for Y in bare:
        eps = max(eps, float(covered(V, F, Y)[1].max()))
    return V, F, eps * (1 + GAP)


def collision_arrays(parts) -> dict:
    """The colliding parts' collision meshes, as collision.npz holds them (but
    the stamp and key): ids, voff, foff (each part's spans), V (float64, CAD
    mm), F (int64, each part's own vertices), S (mm per triangle), reversed
    (per triangle: on a reversed face, space/scene.py turns it); the
    certificates' cvoff, cfoff, cV, cF and eps (per part). Refuses a slack
    past SLACK_MAX."""
    ids, Vs, Fs, Ss, Rs, cVs, cFs, eps = [], [], [], [], [], [], [], []
    for p in parts:
        V, F, S, R, _, shape = collision_mesh(p.solid.wrapped)
        if len(S) and S.max() > SLACK_MAX:
            raise ValueError(f"{p.id}: a collision triangle {S.max():.4f} mm off its surface, past SLACK_MAX "
                             f"{SLACK_MAX} (twin/tessellation.py): tessellate finer or raise it")
        cV, cF, e = certificate(p.solid.wrapped, shape)
        ids.append(p.id)
        Vs.append(V)
        Fs.append(F)
        Ss.append(S)
        Rs.append(R)
        cVs.append(cV)
        cFs.append(cF)
        eps.append(e)
    span = lambda xs: np.cumsum([0] + [len(x) for x in xs])  # noqa: E731
    return {"ids": np.array(ids), "voff": span(Vs), "foff": span(Fs), "V": np.concatenate(Vs),
            "F": np.concatenate(Fs), "S": np.concatenate(Ss), "reversed": np.concatenate(Rs),
            "cvoff": span(cVs), "cfoff": span(cFs), "cV": np.concatenate(cVs), "cF": np.concatenate(cFs),
            "eps": np.array(eps)}


def colliding(parts, catalog: dict) -> list:
    """The parts the space tests (catalog entries without collide: false; the others are enclosed)."""
    return [p for p in parts if catalog["parts"][p.id].get("collide", True) is not False]


def write_collision(parts, out, glb, key: str | None = None) -> dict:
    """collision.npz: collision_arrays of parts (the colliding ones: the space
    tests no other), its stamp (glb: the build's model.glb, twin/tessellation.py
    collision_stamp) and key (content_key; twin/restamp.py passes the one the
    tables were signed with) -> {triangles, zero (share of slack-free
    triangles), max, eps (the certificates' largest)}."""
    a = collision_arrays(parts)
    S = a["S"]
    np.savez_compressed(out, stamp=np.array(collision_stamp(glb)),
                        key=np.array(key or content_key(a)), **a)
    return {"triangles": len(S), "zero": float(np.mean(S < 1e-6)), "max": float(S.max()),
            "eps": float(a["eps"].max())}
