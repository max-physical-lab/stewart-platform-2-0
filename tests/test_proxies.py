"""twin/cuts.py: a hull split into slabs, or cut at its steps, keeps the whole part."""

import numpy as np
import pytest
from scipy.spatial import ConvexHull, Delaunay

from scipy.spatial.transform import Rotation

from twin.cuts import slabs, split, steps


def _dumbbell():
    """Two blobs and a bar between them, a triangle soup (vertices, triangles)."""
    rng = np.random.default_rng(5)
    parts, base = [], 0
    for c, s in (((-60, 0, 0), (12, 10, 9)), ((60, 5, 0), (10, 14, 8)), ((0, 2, 0), (60, 3, 3))):
        p = rng.normal(size=(80, 3)) * s + c
        h = ConvexHull(p)
        parts.append((p, h.simplices + base))
        base += len(p)
    return np.vstack([p for p, _ in parts]), np.vstack([f for _, f in parts])


def _held(pts, faces, cut) -> bool:
    """Whether the pieces' hulls hold every point of the surface (sampled), to 1e-9 mm. By the hulls' planes: a Delaunay cell flat enough
    loses a point 5e-15 mm outside it at any tolerance on its own coordinates."""
    rng = np.random.default_rng(0)
    u = rng.random((len(faces), 40, 2))
    u[u.sum(-1) > 1] = 1 - u[u.sum(-1) > 1]
    a, b, c = (pts[faces[:, k]][:, None] for k in range(3))
    sample = (a + u[..., :1] * (b - a) + u[..., 1:] * (c - a)).reshape(-1, 3)
    held = np.zeros(len(sample), bool)
    for plane in (ConvexHull(p).equations for p in cut):
        held |= (sample @ plane[:, :3].T + plane[:, 3]).max(1) <= 1e-9
    return bool(held.all())


def test_the_pieces_hold_every_point_of_the_surface():
    pts, faces = _dumbbell()
    assert _held(pts, faces, split(pts, faces, 4))


def _stepped(R, base=10.0004):
    """An L along R's z: a 40 × 20 base `base` high, a 10 × 20 prong on it to
    z 30, turned by R; a triangle soup of the two boxes, faces outward."""
    box = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float)
    h = ConvexHull(box)
    f = np.array(
        [s if np.cross(*box[s[1:]] - box[s[0]]) @ (box[s].mean(0) - 0.5) > 0 else s[::-1] for s in h.simplices]
    )
    lower, upper = box * [40, 20, base], box * [10, 20, 30 - base] + [0, 0, base]
    return np.vstack([lower, upper]) @ R.T, np.vstack([f, f + 8])


@pytest.mark.parametrize("seed", range(20))
def test_a_stepped_part_is_cut_at_its_step_and_its_corner_stays_empty(seed):
    """Any turn (float noise on the step's face), its face off the 0.001 grid,
    the step facing up or down (the L upside down)."""
    R = Rotation.random(random_state=seed).as_matrix()  # the legacy RandomState stream: rng= draws another
    pts, faces = _stepped(R)
    for w in (R[:, 2], -R[:, 2]):
        cut = steps(pts, faces, w)
        assert len(cut) == 2 and _held(pts, faces, cut)
        corner = R @ [20, 10, 15]  # beside the prong, above the base: inside the L's hull
        assert Delaunay(pts).find_simplex(corner) >= 0
        assert all(Delaunay(p).find_simplex(corner) < 0 for p in cut)
        assert max(float(np.ptp(p @ R[:, 2])) for p in cut) < 30 - 10.0004 + 2e-3  # the prong's piece: the prong


@pytest.mark.parametrize(
    "name",
    [
        "legs/leg_0/rod_yoke/clamp_a",
        "legs/leg_0/rod_yoke/clamp_b",
        "legs/leg_1/crank_yoke/clamp_a",
        "legs/leg_1/rod/end_plate_a",
        "legs/leg_1/drive/motor_block",
    ],
)  # an odd leg's: its drive mirrored
def test_a_parts_tessellation_faces_out(name, cad_parts):
    """The CAD's own parts (reversed faces were inward, and twin/cuts.py's step
    side flipped): the signed volume of the triangles is the solid's."""
    from twin.proxies import tessellation

    part = _part(name, cad_parts)
    V, F = tessellation(part)
    a, b, c = (V[F[:, i]] for i in range(3))
    vol = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6
    assert abs(vol / part.solid.volume - 1) < 0.02, (vol, part.solid.volume)


def _part(name, parts):
    """The CAD part of a catalog name, of the session's CAD model (conftest.py cad_parts)."""
    import json

    from space.scene import ASSETS

    ids = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    return next(p for p in parts if p.id == ids[name])


@pytest.mark.parametrize("name", ["legs/leg_0/rod/end_plate_a", "legs/leg_1/rod/end_plate_a"])  # even; odd (mirrored)
def test_end_plate_a_is_three_slabs_that_hold_the_part(name, cad_parts):
    """The real part, as twin/proxies.py fits it: 3 pieces of volume, their grown hulls holding every vertex and
    the sampled interior of every triangle, the ungrown hulls summing to well under the one hull's 2.4x."""
    from twin.outer import outer
    from twin.proxies import PAD, RULES, tessellation

    rule, part = RULES["end_plate_a"], _part(name, cad_parts)
    V, F = tessellation(part)
    cut = split(V, F, rule.split)
    assert len(cut) == rule.split == 3 and all(ConvexHull(p).volume > 0 for p in cut)
    assert sum(ConvexHull(p).volume for p in cut) / part.solid.volume < 1.8 < ConvexHull(V).volume / part.solid.volume
    grown = [outer(p, PAD, rule.tol) for p in cut]
    assert all(ConvexHull(g).volume > 0 for g in grown)
    assert _held(V, F, grown) and _held(
        V, np.repeat(np.arange(len(V))[:, None], 3, axis=1), grown
    )  # triangles; vertices


def _lattice_box(nx, ny, nz):
    """The surface of the box [0,nx]×[0,ny]×[0,nz] on the unit lattice, a triangle soup (vertices, triangles):
    edges lie on every integer plane."""
    ids: dict[tuple, int] = {}
    tri = []

    def v(p):
        return ids.setdefault(p, len(ids))

    n = (nx, ny, nz)
    for ax in range(3):
        u, w = (ax + 1) % 3, (ax + 2) % 3
        for side in (0, n[ax]):
            for i in range(n[u]):
                for j in range(n[w]):
                    q = [
                        [side if k == ax else (i + a if k == u else j + b) for k in range(3)]
                        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))
                    ]
                    a, b, c, d = (v(tuple(p)) for p in q)
                    tri += [[a, b, c], [a, c, d]]
    pts = np.array(sorted(ids, key=ids.__getitem__), float)
    return pts, np.array(tri)


@pytest.mark.parametrize("k", [2, 4])
def test_a_box_split_on_its_lattice_planes_is_k_slabs_that_hold_it(k):
    """Edges lie exactly on the cut planes (x = 1, 2, 3): none falls out of both slabs, each slab is its
    share of the box; `split` itself (its axis by SVD, the planes within rounding), and `slabs` exactly."""
    pts, faces = _lattice_box(4, 2, 2)
    for cut in (slabs(pts, faces, np.array([1.0, 0, 0]), [4 / k * i for i in range(1, k)]), split(pts, faces, k)):
        assert len(cut) == k and _held(pts, faces, cut)
        assert np.allclose([ConvexHull(p).volume for p in cut], 16 / k, rtol=1e-9)


def _box(lo, hi, fan=False):
    """The box lo..hi: 8 corners (index x·4 + y·2 + z) and 12 triangles; fan: its x = hi face as 4 triangles
    round an extra vertex (the last point) at that face's center."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    pts = [[(hi if b else lo)[k] for k, b in enumerate((i >> 2 & 1, i >> 1 & 1, i & 1))] for i in range(8)]
    tri = []
    for ax in range(3):
        u, w = (ax + 1) % 3, (ax + 2) % 3
        for side in (0, 1):
            q = [
                sum(b << (2 - k) for k, b in ((ax, side), (u, a), (w, c))) for a, c in ((0, 0), (1, 0), (1, 1), (0, 1))
            ]
            if fan and ax == 0 and side == 1:
                pts.append(list((np.asarray(pts[q[0]]) + pts[q[2]]) / 2))
                tri += [[q[i], q[(i + 1) % 4], 8] for i in range(4)]
            else:
                tri += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
    return np.array(pts), np.array(tri)


def test_a_face_on_a_cut_plane_keeps_its_vertices():
    """A box [0,2]×[0,4]×[0,4] and a smaller [2,4]×[1,3]×[1,3] on it, cut at x = 2: the big one's x = 2 face
    has a vertex of its own at the middle, every edge of it at x = 2, exactly on the cut. The vertex is a
    point of a slab, as are all the others."""
    big, small = _box([0, 0, 0], [2, 4, 4], fan=True), _box([2, 1, 1], [4, 3, 3])
    pts, faces = np.vstack([big[0], small[0]]), np.vstack([big[1], small[1] + len(big[0])])
    assert (pts == [2, 2, 2]).all(axis=1).any()
    cut = slabs(pts, faces, np.array([1.0, 0, 0]), [2.0])
    assert _held(pts, faces, cut)
    held = [any((np.abs(q - p).max(axis=1) < 1e-12).any() for q in cut) for p in pts]
    assert all(held), pts[~np.array(held)]


def test_fatness_is_the_hulls_volume_over_the_parts():
    from twin.proxies import fatness

    assert fatness(*_box([0, 0, 0], [2, 3, 4])) == pytest.approx(1.0)
    pts, faces = _stepped(np.eye(3), base=10.0)  # an L: 40×20×10 base, 10×20×20 prong (the hull adds a wedge)
    assert fatness(pts, faces) == pytest.approx(
        (40 * 20 * 10 + 10 * 20 * 20 + 0.5 * 30 * 20 * 20) / (40 * 20 * 10 + 10 * 20 * 20)
    )


LATER = {"crank_hub", "gear_output"}  # parts the build installs over the plain STEP's (twin/build.py assemble)


def test_a_whole_hull_past_the_limit_says_why_and_one_within_it_says_nothing(cad_parts):
    """The rules' fat_ok marks (twin/proxies.py): a part whose hull is past FAT is marked, one within it is not
    (a stale mark hides the next growth). The parts the plain STEP has (LATER come over it)."""
    from twin.proxies import FAT, RULES, fatness, tessellation

    seen = 0
    for role, rule in RULES.items():
        if rule.shape != "hull" or rule.split > 1 or rule.axis or role in LATER:
            continue
        try:
            part = _part(f"legs/leg_0/{rule.parts[0]}", cad_parts)
        except StopIteration:
            continue
        seen += 1
        assert (fatness(*tessellation(part)) > FAT) == bool(rule.fat_ok), role
    assert seen >= 5  # end_plate_a and end_plate_b are split: five unsplit hulls remain
