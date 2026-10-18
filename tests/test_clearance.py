"""The two-joint clearance tables (space/clearance.py, space/cleartables.py):
each pair's placement from its two joints is the platform's own, a CLEAR
cell clears its base everywhere in it, and the query finds only CLEAR
cells; the fast mesh test takes them as a certificate."""

import math

import coal
import numpy as np
import pytest

from space import clearance as cl
from space.cleartables import FILE, Tables, require
from space.collide import CLEAR, Collider
from space.nbclear import clear
from space.platform import Platform
from space.scene import ASSETS, load_scene


@pytest.fixture(scope="module")
def setup():
    if not (ASSETS / FILE).exists():
        pytest.fail(f"{ASSETS / FILE} missing: run `npm run clearance` first")
    C = Collider(load_scene())
    return C, cl.specs(C, CLEAR), Tables.load(C)


def test_a_pairs_placement_is_its_two_joints(setup):
    C, specs, _ = setup
    P, rng, worst = Platform(C.rig), np.random.default_rng(1), 0.0
    assert len(specs) > 1000
    for x in [np.zeros(6), *rng.uniform(-1, 1, (12, 6)) * [30, 30, 30, 10, 10, 10]]:
        P.reset()
        r = P.solve(x)
        assert r.ok
        R, t = C.placed(C.placement.pose_state(r))
        for s in specs:
            i, k = C.pairs[s.n][:2]
            Rf, tf = s.T(r.q[s.a], r.q[s.b])
            worst = max(worst, np.abs(R[i].T @ R[k] - Rf).max(), np.abs(R[i].T @ (t[k] - t[i]) - tf).max() / 100)
    assert worst < 1e-12


def _leaves(child, root):
    """(code, a0, b0, size) of every leaf of the table at root."""
    out, stack = [], [(root, -math.pi, -math.pi, 2 * math.pi)]
    while stack:
        n, a0, b0, s = stack.pop()
        c = child[n]
        if c < 0:
            out.append((c, a0, b0, s))
            continue
        h = s / 2
        stack += [(root + c + j, a0 + (h if j >= 2 else 0), b0 + (h if j % 2 else 0), h) for j in range(4)]
    return out


def test_every_point_of_a_clear_cell_clears_its_base(setup):
    C, specs, T = setup
    assert len(T) == len(specs) and (T.tab >= 0).sum() == len(specs)
    rng, I, checked = np.random.default_rng(2), coal.Transform3s(np.eye(3), np.zeros(3)), 0
    by = {s.n: s for s in specs}
    for n in rng.choice(np.flatnonzero(T.tab >= 0), 60, replace=False):
        s, t = by[n], T.tab[n]
        clear_cells = [x for x in _leaves(T.child, T.root[t]) if x[0] == cl.CLEAR]
        i, k = C.pairs[n][:2]
        for j in rng.choice(len(clear_cells), min(4, len(clear_cells)), replace=False):
            _, a0, b0, size = clear_cells[j]
            for qa, qb in [(a0, b0), (a0 + size, b0 + size), *(rng.uniform(0, 1, (2, 2)) * size + [a0, b0])]:
                req, res = coal.DistanceRequest(), coal.DistanceResult()
                coal.distance(C.parts[i]["bvh"], I, C.parts[k]["bvh"], coal.Transform3s(*s.T(qa, qb)), req, res)
                assert res.min_distance > s.base, (C.names[i], C.names[k], qa, qb, res.min_distance)
                checked += 1
    assert checked > 100


def test_the_query_meets_only_clear_cells(setup):
    _, _, T = setup
    rng, stack = np.random.default_rng(3), (np.empty(64, np.int64), np.empty(64), np.empty(64), np.empty(64))
    for t in rng.choice(len(T), 200, replace=False):
        leaves = _leaves(T.child, T.root[t])
        for _ in range(10):
            qa, qb = rng.uniform(-math.pi, math.pi, 2)
            ha, hb = rng.uniform(0, 0.05, 2)
            want = all(c == cl.CLEAR for c, a0, b0, s in leaves
                       if a0 <= qa + ha and qa - ha <= a0 + s and b0 <= qb + hb and qb - hb <= b0 + s)
            inside = -math.pi <= qa - ha and qa + ha <= math.pi and -math.pi <= qb - hb and qb + hb <= math.pi
            assert clear(T.root[t], T.child, qa, qb, ha, hb, *stack) == (want and inside)


def test_another_assembly_gets_no_tables_and_the_assets_space_refuses_it(setup, tmp_path):
    C, _, _ = setup
    with np.load(ASSETS / FILE) as f:
        d = {k: f[k] for k in f.files}
    np.savez(tmp_path / FILE, **{**d, "signature": np.array("0")})
    assert len(Tables.load(C, tmp_path / FILE)) == 0 and (Tables.load(C, tmp_path / "none.npz").tab < 0).all()
    scene = load_scene()
    require(scene, CLEAR)
    for path, margin in ((tmp_path / FILE, CLEAR), (tmp_path / "none.npz", CLEAR), (ASSETS / FILE, CLEAR + 1)):
        with pytest.raises(ValueError):
            require(scene, margin, path)
