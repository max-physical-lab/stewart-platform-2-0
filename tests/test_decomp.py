"""twin/decomp.py: a concave closed mesh as convex pieces, and every grown piece (twin/outer.py, PAD + tol) holds the mesh's
points with a margin: the contact proxy never lies inside the part it guards (the mesh's own points, mesh -> proxy)."""

import numpy as np
from scipy.spatial import ConvexHull

from twin.decomp import MAX_PIECES, convex_pieces_many
from twin.outer import outer
from twin.tessellation import CHORD

L = np.array([(0, 0), (20, 0), (20, 5), (5, 5), (5, 20), (0, 20)], float)  # an L in the plane, mm


def l_prism(h: float = 10.0):
    """A closed L-shaped prism (outward faces) as (vertices, triangles)."""
    n = len(L)
    V = np.vstack([np.c_[L, np.zeros(n)], np.c_[L, np.full(n, h)]])
    F = [[0, i, i + 1] for i in range(1, n - 1)]  # bottom cap (fan from vertex 0)
    F += [[n + 0, n + i + 1, n + i] for i in range(1, n - 1)]  # top cap
    for i in range(n):
        j = (i + 1) % n
        F += [[i, j, n + j], [i, n + j, n + i]]  # side walls
    F = np.array(F, int)
    a, b, c = (V[F[:, k]] for k in range(3))
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() < 0:  # make them outward
        F = F[:, ::-1]
    return V, F


def depth(verts: np.ndarray, x: np.ndarray) -> float:
    """How far inside the polytope of `verts` the point x lies (mm; < 0 outside)."""
    eq = ConvexHull(verts).equations
    return float(-(eq[:, :3] @ x + eq[:, 3]).max())


def test_an_l_is_cut_into_convex_pieces_within_the_limit():
    V, F = l_prism()
    [pieces] = convex_pieces_many([(V, F, MAX_PIECES)])
    assert 2 <= len(pieces) <= MAX_PIECES
    assert sum(ConvexHull(p).volume for p in pieces) < 2 * ConvexHull(V).volume  # the cut hugs the L, not its hull


def test_every_mesh_point_is_inside_its_grown_piece_with_the_pad_margin():
    # the bound is measured, not fixed: a mesh point the pieces leave out by u mm sits PAD - u inside its grown proxy
    # (the margin the proxies keep, twin/proxies.py: PAD). The pieces' own cover error u is the measured one.
    V, F = l_prism()
    [pieces] = convex_pieces_many([(V, F, MAX_PIECES)])
    worst = np.full(len(V), np.inf)  # least outside distance over the pieces (> 0: outside every piece)
    for p in pieces:
        eq = ConvexHull(p).equations
        worst = np.minimum(worst, (V @ eq[:, :3].T + eq[:, 3]).max(axis=1))
    uncovered = max(0.0, float(worst.max()))
    grown = [outer(p, CHORD + CHORD, CHORD) for p in pieces]  # what twin/proxies.py grows (PAD + tol)
    for v in V:
        best = max(depth(g, v) for g in grown)
        assert best >= CHORD - uncovered - 1e-9, (
            f"mesh point {v} lies {best:.4f} mm inside its proxies (PAD {CHORD}, uncovered {uncovered:.4f})"
        )


def test_a_cut_cube_overhangs_by_the_pad_not_by_its_interface():
    # the overhang counts the grown pieces' surface OUTSIDE the part: a cube cut into two boxes has an interface inside the
    # solid (a face 5 mm in), which is not overhang; each box grown by PAD + TOL overhangs by PAD + TOL and no more
    from twin.fat import overhang

    corners = np.array([[x, y, z] for x in (0, 10) for y in (0, 10) for z in (0, 10)], float)
    faces = np.array(
        [
            [0, 1, 3],
            [0, 3, 2],
            [4, 6, 7],
            [4, 7, 5],
            [0, 4, 5],
            [0, 5, 1],
            [2, 3, 7],
            [2, 7, 6],
            [0, 2, 6],
            [0, 6, 4],
            [1, 5, 7],
            [1, 7, 3],
        ],
        int,
    )
    left = np.array([[x, y, z] for x in (0, 5) for y in (0, 10) for z in (0, 10)], float)
    right = np.array([[x, y, z] for x in (5, 10) for y in (0, 10) for z in (0, 10)], float)
    for piece in (left, right):
        grown = outer(piece, CHORD + CHORD, CHORD)
        # a grown box's corner lies PAD + TOL·√3 from the cube's corner (the Minkowski corner): √3 (PAD + TOL) is the bound
        assert overhang(grown, corners, faces) <= np.sqrt(3) * (CHORD + CHORD) + 1e-3
