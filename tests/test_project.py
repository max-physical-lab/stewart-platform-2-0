"""One function for every input (space/project.py): the farthest certified
pose along a segment, and per axis the connected interval around a pose;
the Stream gate keeps to both (host/safety/guard.py), the pages ask for ranges
(host/served/realcmd.py)."""

import numpy as np
import pytest

from host.safety.guard import Safety
from space.project import project, ranges
from space.space import FAST, run
from space.runtime import server
from tests.built import home

NUDGE = np.array([0.05, 0.05, 0.05, 0.05, 0.05, 0.05])  # mm, deg: past the walks' TOL (0.01, 0.005)
AXES = (1, 3, 5)  # y, roll, yaw


@pytest.fixture(scope="module")
def raw():
    srv = server()
    return srv.space, srv.space.platform()


@pytest.fixture(scope="module")
def home_ranges(raw):
    sp, P = raw
    r = run(ranges(sp, P, home()))
    return r


@pytest.fixture(scope="module")
def safety():
    s = Safety()
    yield s
    s.close()


def test_ranges_hold_the_pose(home_ranges):
    lo, hi = np.array(home_ranges["lo"]), np.array(home_ranges["hi"])
    assert (
        (lo < home()).all() and (home() < hi).all() and all(home_ranges["why"]["lo"]) and all(home_ranges["why"]["hi"])
    )


@pytest.mark.parametrize("k", AXES)
def test_an_end_nudged_inside_passes_the_stream_gate_unchanged_outside_it_stops(safety, home_ranges, k):
    for end, sign in ((home_ranges["lo"][k], -1), (home_ranges["hi"][k], 1)):
        safety.start(home())
        inside = home().copy()
        inside[k] = end - sign * NUDGE[k]
        assert np.allclose(safety.stream(inside), inside, atol=1e-9) and safety.limit is None
        safety.start(home())
        outside = home().copy()
        outside[k] = end + sign * NUDGE[k]
        got = safety.stream(outside)
        assert abs(got[k] - end) < 0.02 and safety.limit is not None, (k, end, got[k], safety.limit)


def test_project_is_the_stream_walk(raw, home_ranges):
    sp, P = raw
    P.reset()
    assert sp.check(P, home(), FAST)["stop"] is None
    to = home().copy()
    to[3] += 60  # roll far past the wall
    r = project(sp, P, to)
    assert r["stop"] and abs(r["pose"][3] - home_ranges["hi"][3]) < 0.02


DISCONNECTED = np.array(
    [25.743, 6.799, 31.329, -9.754, -17.094, -28.927]
)  # roll+: the FAST wall at 14.17°, free again from 20.22° to
# 30.57° (a random search over the built geometry, the 108.6 mm crank; the 2026-10 pose [-14.374, 24.0, 32.029, …] is connected now)


def test_a_disconnected_slice_gives_only_the_poses_component(raw):
    sp, P = raw
    r = run(ranges(sp, P, DISCONNECTED))
    # the FAST wall is the certificates' (space/drift.py: their bound less eps_i + eps_k: sound, so tighter): 14.17
    assert 13.5 < r["hi"][3] < 15, r["hi"][3]
    beyond = DISCONNECTED.copy()
    beyond[3] = 25.0
    Q = sp.platform()
    assert sp.check(Q, beyond, FAST)["stop"] is None  # on the wall's far side, the slice is feasible again
    assert r["why"]["hi"][3]  # but the interval stops at the wall between


def test_a_box_bounds_the_walks_its_ends_free(raw, home_ranges):
    sp, P = raw
    near = np.array([5, 5, 5, 2, 2, 2], float)  # inside every wall at home
    r = run(ranges(sp, P, home(), (home() - near, home() + near)))
    assert np.allclose(r["lo"], home() - near) and np.allclose(r["hi"], home() + near)
    assert not any(r["why"]["lo"]) and not any(r["why"]["hi"])
    k = 3  # a box past roll's wall: the wall, as without one
    far = home().copy()
    far[k] += 60
    r = run(ranges(sp, P, home(), (home() - near, far)))
    assert abs(r["hi"][k] - home_ranges["hi"][k]) < 0.02 and r["why"]["hi"][k]
