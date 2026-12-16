"""The one wall (space/project.py, space/probe.py fast): the fast mesh test
is an inner side of the mesh test, its walks stop at or before the mesh
wall, never in contact, and its verdict is the pose's alone."""

import numpy as np
import pytest

from space.space import FAST
from tests.rays import RHO, rays
from space.runtime import Space
from tests.built import home

RAYS = rays(6, 11)  # directions on the [mm, deg·ρ] sphere
REACH = 260.0


@pytest.fixture(scope="module")
def space():
    return Space()


def _walk(s, to, meshes):
    s.reset()
    assert s.check(home(), meshes=False) is None
    return s.segment(to, meshes=meshes)


@pytest.fixture(scope="module")
def stops(space):
    """Each ray's fast stop and the mesh walk's u on it."""
    out = []
    for d in RAYS:
        to = home() + REACH * d
        f = _walk(space, to, FAST)
        m = _walk(space, to, True)
        out.append((to, f, m))
    return out


def test_the_fast_walk_stops_at_or_before_the_mesh_wall_never_in_contact(space, stops):
    for to, f, m in stops:
        # the walk is straight from home, so compare the dominant component (largest |to - home|) with 0.02 in its own units:
        # mm for a translation, deg for a rotation (the mesh walk backs 0.01 off a reach, TOL 0.01)
        j = int(np.argmax(np.abs(to - home())))
        assert abs(f.pose[j] - home()[j]) <= abs(m.pose[j] - home()[j]) + 0.02, (to, f.stop, m.stop)
        _walk(space, f.pose, FAST)  # the platform at the fast stop, on its branch
        assert space.check(f.pose, meshes=True) is None  # the mesh test takes it, the error ball too
        rep = space.report(f.pose)
        assert "reach" not in rep and not rep["joints"]
        assert all(
            p["d"] >= space.margin or (p["d"] > 0 and "legs/leg_" in p["a"] and p["a"][:11] == p["b"][:11])
            for p in rep["pairs"]
        ), rep["pairs"]  # clear by the margin (a leg's own parts: not touching)


def test_poses_around_the_fast_wall_it_passes_the_meshes_pass(space, stops):
    rng = np.random.default_rng(3)
    for _to, f, _ in stops:
        for _ in range(6):  # the boundary's neighbourhood, both sides
            x = f.pose + rng.normal(0, 1, 6) * np.r_[0.6, 0.6, 0.6, 0.6 / RHO, 0.6 / RHO, 0.6 / RHO]
            w = _walk(space, x, FAST)
            if w.stop is None:  # reached on the fast wall: the mesh test takes it
                assert space.check(x, meshes=True) is None, x


def test_a_fast_verdict_is_the_poses_alone(space, stops):
    fresh = Space()  # same engine, a platform that walked nowhere
    for _to, f, _ in stops:
        for u in (0.999, 1.0, 1.001):
            x = home() + u * (f.pose - home())
            a = _walk(space, x, FAST).stop is None
            fresh.reset()
            fresh.check(home(), meshes=False)
            b = fresh.segment(x, meshes=FAST).stop is None
            assert a == b, x


# a pose the kinematic gate admits in contact and the fast gate refuses (measured on the 108.6 mm crank by a grid search over
# roll, pitch and yaw: the kinematic walk ends with a 0.9 mm pair penetration, the fast one short of it)
CONTACT_WITNESS = np.array([0, 0, 0, -45, -20, 0], float)  # an offset from home


def test_the_kinematic_gate_admits_a_contact_the_fast_one_stops_short_of(space):
    to = home() + CONTACT_WITNESS
    k, f = _walk(space, to, False), _walk(space, to, FAST)
    # measured regression value: 0.9 mm measured penetration, threshold at about half of it
    assert min(p["d"] for p in space.report(k.pose)["pairs"]) < -0.5  # the kinematic gate ends in contact
    assert k.stop is not None and f.stop is not None
    # 0.02° of roll tolerance (each walk bisects to TOL 0.01): the fast walk stops no further along the roll than the kinematic one
    assert f.pose[3] >= k.pose[3] - 0.02, (k.pose[3], f.pose[3])
    assert not [p for p in space.report(f.pose)["pairs"] if p["d"] < 0]


# single-joint moves from home into the mesh wall; the wall is the mesh walk's stop, derived per run. Targets only have to lie past it:
# measured regression value: −40 is 0.8° past joint 3's wall at −39.2 (108.6 mm build); −80 is a pinned far target, past joint 1's wall
@pytest.mark.parametrize("k, end", [(3, -40), (1, -80)])
def test_from_home_the_stream_stops_at_or_inside_the_mesh_wall(space, k, end):
    to = home().copy()
    to[k] = end
    f, m = _walk(space, to, FAST), _walk(space, to, True)
    tol = 0.02  # the walks' bisection (TOL 0.01) and the mesh walk's back-off
    assert m.stop is not None and f.pose[k] >= m.pose[k] - tol, (
        f.pose[k],
        m.pose[k],
    )  # the mesh wall ends it short of `end`


# rays whose fast stop the mesh test refused: the fast slab's Gilbert axis (REFINE)
# clears what the mesh test's own axis did not
REFUSED = [
    [0.057032, -0.157697, -0.124609, -0.281329, 0.207379, 0.131841],  # L0 motor_block × end_plate
    [-0.611887, 0.368768, 0.338164, -0.177074, 0.01917, 0.151747],
]  # L4 × L5 rod_yoke clamps


@pytest.mark.parametrize("d", REFUSED)
def test_the_mesh_test_passes_what_the_fast_one_passed(space, d):
    f = _walk(space, home() + 260 * np.array(d), FAST)
    assert f.stop is not None
    fresh = Space(space.srv)
    try:
        fresh.reset()
        assert fresh.check(f.pose, meshes=True) is None
    finally:
        fresh.close()
