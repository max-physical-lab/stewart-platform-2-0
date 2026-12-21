"""twin/deflection.py: every true surface point lies within some collision
triangle's slack (the bound space/collide.py SLACK rests on), sampled by
another, finer tessellation (not the samples the build measured the slack
at): its nodes (on the true surface) and a random point inside each of its
triangles, mapped onto the true surface by the face's (u, v) (the interior
face_slack proves by its leaves), on the parts whose clearances bound the motion space and
the largest slacks'; twin/nbcover.py's nearest triangle is numpy's; the
leaves' bound is never under a dense sampling's (twin/nbpieces.py)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from space.scene import ASSETS
from twin.tessellation import SLACK_MAX

PARTS = [
    "legs/leg_0/rod_yoke/clamp_b",
    "legs/leg_3/crank_yoke/clamp_a",
    "legs/leg_3/rod/end_plate_a",
    "frame/top_plate",
    "legs/leg_2/drive/motor_block",  # names: the space's binding pairs
    "frame/camera/board",
    "legs/leg_3/crank/hub",
]  # the largest slacks (B-spline; cylinders and tori)
CHECK, CHECK_ANGLE = 0.001, 0.05  # mm, rad: the sampling tessellation (not the build's FINE)
VOLUME = 1e-2  # a part's mesh volume off its B-rep's, relative: the chords cut ≤ 0.45 % (threaded screws), median 0.06 %; a face inward: its whole share


def point_triangle(p, A, B, C) -> np.ndarray:
    """Distance from points p (…×3) to triangles (A, B, C broadcast with p's leading axes), in numpy."""
    ab, ac, ap = B - A, C - A, p - A
    d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
    bp, cp = p - B, p - C
    d3, d4, d5, d6 = (ab * bp).sum(-1), (ac * bp).sum(-1), (ab * cp).sum(-1), (ac * cp).sum(-1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    den = np.where(va + vb + vc == 0, 1.0, va + vb + vc)
    q = A + (vb / den)[..., None] * ab + (vc / den)[..., None] * ac
    with np.errstate(divide="ignore", invalid="ignore"):
        e1 = np.clip(d1 / np.where(d1 == d3, 1, d1 - d3), 0, 1)
        e2 = np.clip(d2 / np.where(d2 == d6, 1, d2 - d6), 0, 1)
        e3 = np.clip((d4 - d3) / np.where((d4 - d3) + (d5 - d6) == 0, 1, (d4 - d3) + (d5 - d6)), 0, 1)
    edge = np.minimum.reduce(
        [
            np.linalg.norm(p - (A + e1[..., None] * ab), axis=-1),
            np.linalg.norm(p - (A + e2[..., None] * ac), axis=-1),
            np.linalg.norm(p - (B + e3[..., None] * (C - B)), axis=-1),
        ]
    )
    inside = (va >= 0) & (vb >= 0) & (vc >= 0) & (va + vb + vc > 0)  # a degenerate triangle: its edges
    return np.where(inside, np.minimum(np.linalg.norm(p - q, axis=-1), edge), edge)


def test_the_kernels_nearest_triangle_is_numpys():
    from twin.deflection import covered

    rng = np.random.default_rng(3)
    X = rng.normal(size=(60, 3))
    T = rng.integers(0, 60, size=(80, 3))
    X[10] = (X[11] + X[12]) / 2  # degenerate ones: collinear, a repeated vertex, a point; and a sliver
    X[13] = X[14] + (X[15] - X[14]) * 0.3 + 1e-9 * np.cross(X[15] - X[14], [0, 0, 1])
    T[:5] = [10, 11, 12], [3, 4, 3], [5, 5, 5], [13, 14, 15], [6, 7, 8]
    Y = rng.normal(size=(300, 3)) * 1.5
    tri, d = covered(X, T, Y)
    ref = point_triangle(Y[:, None], X[T][:, 0], X[T][:, 1], X[T][:, 2])
    assert np.allclose(d, ref.min(1), atol=1e-12) and np.allclose(ref[np.arange(len(Y)), tri], d, atol=1e-12)


def test_the_leaves_bound_a_fine_triangle_past_its_nodes():
    """A saddle's coarse grid against a finer one: a fine triangle's interior lies farther from the coarse
    mesh than its nodes (the union of triangles is not convex), and the leaves' bound covers it."""
    from twin.deflection import covered, fine_bound

    def grid(nu, nv):
        u, v = np.meshgrid(np.linspace(-2, 2, nu), np.linspace(-2, 2, nv), indexing="ij")
        X = np.stack([u.ravel(), v.ravel(), 0.3 * (u.ravel() ** 2 - v.ravel() ** 2)], 1)
        i = np.arange(nu * nv).reshape(nu, nv)
        a, b, c, d = i[:-1, :-1].ravel(), i[1:, :-1].ravel(), i[1:, 1:].ravel(), i[:-1, 1:].ravel()
        return X, np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])

    X, T = grid(9, 7)
    Y, Tf = grid(37, 23)
    Y += np.random.default_rng(1).normal(scale=1e-4, size=Y.shape)  # the grids share no node
    st = np.zeros(4)
    w = fine_bound(X, T, Y, Tf, st)
    assert st[2] == 0  # every leaf cut to within TAU of its floor or its own vertices
    u = np.random.default_rng(2).random((len(Tf), 40, 2))
    u = np.where(u.sum(-1, keepdims=True) > 1, 1 - u, u)
    A, B, C = (Y[Tf[:, k]][:, None] for k in range(3))
    P = (A + u[..., :1] * (B - A) + u[..., 1:] * (C - A)).reshape(-1, 3)
    _, d = covered(X, T, P)
    _, dn = covered(X, T, Y)
    assert (d - dn[Tf].max(1).repeat(40)).max() > 0.01  # the nodes' argument fails here (0.013 mm past them)
    W = X[T]
    over = max(
        float((point_triangle(c[:, None], W[:, 0], W[:, 1], W[:, 2]) - w).min(1).max()) for c in np.array_split(P, 64)
    )
    assert over <= 1e-12, f"a fine triangle's point {over:.5f} mm past every triangle's bound"


def lifted(face, nodes, rng) -> np.ndarray:
    """A true point inside each of a meshed face's triangles: a random point of the triangle in the surface's
    (u, v), mapped by the surface (the triangle's chord can lie off it: OCCT's torus at CHECK records 0.0069 mm
    on the camera board)."""
    # OCP exports these, its stubs do not
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopLoc import TopLoc_Location

    tri = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    assert tri.HasUVNodes()
    UV = np.array([(q.X(), q.Y()) for q in (tri.UVNode(i) for i in range(1, tri.NbNodes() + 1))])
    surf = BRepAdaptor_Surface(face)  # the face's location applied, as its nodes
    at = lambda uv: np.array([(p.X(), p.Y(), p.Z()) for p in (surf.Value(a, b) for a, b in uv)])
    assert np.abs(at(UV[:50]) - nodes[0][:50]).max() < 1e-3  # the nodes' own map (an edge node: within its tolerance)
    W = UV[nodes[1]]
    u = rng.random((len(W), 2))
    u = np.where(u.sum(1, keepdims=True) > 1, 1 - u, u)
    return at(W[:, 0] + u[:, :1] * (W[:, 1] - W[:, 0]) + u[:, 1:] * (W[:, 2] - W[:, 0]))


@pytest.fixture(scope="module")
def solids(cad_parts):  # the session's CAD model (conftest.py): loaded once, not per module
    names = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    by_id = {p.id: p for p in cad_parts}
    return {n: by_id[names[n]].solid.wrapped for n in PARTS if names.get(n) in by_id}


@pytest.mark.slow  # the sampled parts' true points against their meshes' slack (jobdesk 43220 before the kernel swap: 357 s)
def test_every_true_point_lies_within_its_triangles_slack(solids):
    from twin.deflection import _faces, _nodes, collision_mesh, covered, meshed

    assert len(solids) >= 6, sorted(solids)
    rng, worst, checked = np.random.default_rng(5), -np.inf, 0
    for name, solid in solids.items():
        V, F, S, _, tol, _ = collision_mesh(solid)
        assert S.max() <= SLACK_MAX
        at, solid_checked = 0, 0
        for f, g in zip(_faces(meshed(solid, tol)), _faces(meshed(solid, CHECK, CHECK_ANGLE)), strict=True):
            got, fine = _nodes(f), _nodes(g)
            if got is None:  # no triangles (the build skips it too)
                continue
            n = len(got[1])
            s = S[at : at + n]
            at += n
            if fine is None or not n:
                continue
            Y = np.concatenate([fine[0], lifted(g, fine, rng)])  # another tessellation's nodes and interiors
            for chunk in np.array_split(Y, max(1, len(Y) // 200)):
                # covered()'s nearest triangle is point_triangle's minimum (test_the_kernels_nearest_triangle_is_numpys)
                tri, dist = covered(V, F[at - n : at], chunk)
                worst = max(worst, float((dist - s[tri]).max()))
                solid_checked += len(chunk)
        assert solid_checked > 0, f"{name}: no point was checked"
        checked += solid_checked
    assert checked > 0, "no point was checked"
    assert worst <= 0, f"a true point {worst:.5f} mm past its nearest triangle's slack"


def test_the_collision_meshes_load_whole_and_within_slack_max():
    from space.scene import load_collision

    meshes = load_collision(ASSETS / "collision.npz")
    parts = json.loads((ASSETS / "catalog.json").read_text())["parts"]
    assert set(meshes) == {e["id"] for e in parts if e.get("collide", True) is not False}  # the ones the space tests
    for m in meshes.values():
        assert len(m.S) == len(m.F) and (not len(m.F) or (m.F.min() >= 0 and m.F.max() < len(m.V)))
        assert not len(m.S) or 0 <= m.S.min() <= m.S.max() <= SLACK_MAX


def test_the_mapped_collision_meshes_are_load_collisions_read_only(tmp_path, monkeypatch):
    from space.scene import load_collision, mapped_collision

    monkeypatch.setenv("SP2_ARRAY_CACHE", str(tmp_path / "arrays"))
    want = load_collision(ASSETS / "collision.npz")
    for _ in range(2):  # built, then mapped
        got = mapped_collision(ASSETS / "collision.npz")
        assert list(got) == list(want)
        for pid, m in got.items():
            w = want[pid]
            for a, b in ((m.V, w.V), (m.F, w.F), (m.S, w.S), (m.cert[0], w.cert[0]), (m.cert[1], w.cert[1])):
                assert a.dtype == b.dtype and np.array_equal(a, b) and not a.flags.writeable
            assert m.cert[2] == w.cert[2]


def test_a_stale_collision_mesh_is_refused(tmp_path, monkeypatch):
    from space.scene import load_collision, mapped_collision

    monkeypatch.setenv("SP2_ARRAY_CACHE", str(tmp_path / "arrays"))
    (tmp_path / "model.glb").write_bytes(b"another build")
    np.savez(
        tmp_path / "collision.npz",
        stamp=np.array("old"),
        ids=np.array(["a"]),
        voff=np.array([0, 0]),
        foff=np.array([0, 0]),
        V=np.zeros((0, 3)),
        F=np.zeros((0, 3), np.int64),
        S=np.zeros(0),
    )
    for load in (load_collision, mapped_collision):
        with pytest.raises(ValueError, match="stale"):
            load(tmp_path / "collision.npz")
        with pytest.raises(FileNotFoundError, match="npm run build"):
            load(tmp_path / "none" / "collision.npz")


def test_the_stamp_is_the_whole_glbs_digest_and_a_changed_mesh_is_refused(tmp_path, monkeypatch):
    """collision_stamp streams the GLB (#410): its digest is the whole bytes' (past the read buffer, a byte at either end),
    and a collision.npz stamped for one GLB is refused beside another."""
    import hashlib

    from space.scene import load_collision, mapped_collision
    from twin.tessellation import collision_stamp

    monkeypatch.setenv("SP2_ARRAY_CACHE", str(tmp_path / "arrays"))
    glb = tmp_path / "model.glb"
    body = bytes(range(256)) * 40_000  # 10 MB: many reads of file_digest's buffer
    glb.write_bytes(body)
    stamp = collision_stamp(glb)
    assert stamp.split("-")[0] == hashlib.sha256(body).hexdigest()[:16]
    np.savez(
        tmp_path / "collision.npz",
        stamp=np.array(stamp),
        ids=np.array(["a"]),
        voff=np.array([0, 0]),
        foff=np.array([0, 0]),
        V=np.zeros((0, 3)),
        F=np.zeros((0, 3), np.int64),
        S=np.zeros(0),
    )
    for load in (
        load_collision,
        mapped_collision,
    ):  # its own build's: past the stamp (the arrays here predate the winding), not stale
        with pytest.raises(ValueError, match="predates"):
            load(tmp_path / "collision.npz")
    for at in (0, len(body) // 2, len(body) - 1):  # a changed byte anywhere in the mesh
        glb.write_bytes(body[:at] + bytes([body[at] ^ 1]) + body[at + 1 :])
        assert collision_stamp(glb) != stamp
        for load in (load_collision, mapped_collision):
            with pytest.raises(ValueError, match="stale"):
                load(tmp_path / "collision.npz")


def test_a_collision_file_that_changes_under_its_build_is_not_stored_under_the_old_name(tmp_path, monkeypatch):
    from space import scene

    monkeypatch.setenv("SP2_ARRAY_CACHE", str(tmp_path / "arrays"))
    monkeypatch.setattr(
        scene.hashlib, "file_digest", lambda f, _alg: scene.hashlib.sha256(b"before a rebuild")
    )  # named, then rebuilt
    with pytest.raises(ValueError, match="changed while it was read"):
        scene.mapped_collision(ASSETS / "collision.npz")
    assert not [d for d in (tmp_path / "arrays").glob("collision-meshes-*") if d.is_dir()]


def test_every_collision_mesh_faces_out_and_holds_its_solids_volume():
    from space.scene import load_collision  # the reversed faces turned

    meshes = load_collision(ASSETS / "collision.npz")
    vol = {e["id"]: e["volume"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    worst = 0.0
    for pid, m in meshes.items():
        if not len(m.F) or vol[pid] < 1.0:
            continue
        a, b, c = (m.V[m.F[:, i]] for i in range(3))
        v = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)
        worst = max(worst, abs(v - vol[pid]) / vol[pid])
    assert worst < VOLUME, f"a part's mesh volume {worst:.2%} off its solid's (a face inward?)"


def test_the_stamp_hashes_the_meshing_code_it_imports():
    from source.closure import imports
    from twin.tessellation import GENERATOR

    assert set(GENERATOR) == {f for f in imports(["twin/deflection.py"]) if not f.startswith("source/")}


def test_every_collision_point_lies_within_its_certificates_eps():
    """space/drift.py's fast certificates run on each part's coarse mesh: a pass there must be a pass on
    the collision mesh, so every collision point lies within eps (as space/scene.py loads it) of it —
    sampled here inside the triangles, not at the nodes the build measured."""
    from space.scene import load_collision
    from twin.deflection import covered

    rng, worst, certified = np.random.default_rng(7), -np.inf, 0
    for m in load_collision(ASSETS / "collision.npz").values():
        cV, cF, eps = m.cert
        if cV is m.V:  # no certificate: the part's own collision mesh, eps 0
            continue
        certified += 1
        T = m.V[m.F[rng.integers(0, len(m.F), min(len(m.F), 4000))]]
        u = rng.random((len(T), 2))
        u = np.where(u.sum(1, keepdims=True) > 1, 1 - u, u)  # uniform on each triangle
        Y = T[:, 0] + u[:, :1] * (T[:, 1] - T[:, 0]) + u[:, 1:] * (T[:, 2] - T[:, 0])
        worst = max(worst, float((covered(cV, cF, np.concatenate([Y, (T[:, 0] + T[:, 1]) / 2]))[1] - eps).max()))
    assert certified > 0, "no part carries a certificate"
    assert worst <= 0, f"a collision point {worst:.5f} mm past its certificate's eps"
