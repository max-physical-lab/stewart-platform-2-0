"""One function for every input (space/project.py): the farthest certified
pose along a segment, and per axis the connected interval around a pose;
the Stream gate keeps to both (host/safety.py), the pages ask for ranges
(host/commands.py)."""

import time

import numpy as np
import pytest

from host.live import Live
from host.safety import Safety
from space.project import project, project_many, ranges
from space.space import FAST, run
from twin.space import server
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
    t0 = time.perf_counter()
    r = run(ranges(sp, P, home()))
    print(f"ranges at home: {(time.perf_counter() - t0) * 1e6:.0f} µs")
    return r


@pytest.fixture(scope="module")
def safety():
    s = Safety()
    yield s
    s.close()


def test_ranges_hold_the_pose(home_ranges):
    lo, hi = np.array(home_ranges["lo"]), np.array(home_ranges["hi"])
    assert (lo < home()).all() and (home() < hi).all() and all(home_ranges["why"]["lo"]) and all(home_ranges["why"]["hi"])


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


DISCONNECTED = np.array([-14.374, 24.0, 32.029, -8.661, -0.418, -9.306])  # roll+: the FAST wall at 12.91°, free again 24.7–24.85°
# (the meshes' own bounds: 14.28°, 24.3–25.05°; the certificates' are tighter by their eps)


def test_a_disconnected_slice_gives_only_the_poses_component(raw):
    sp, P = raw
    r = run(ranges(sp, P, DISCONNECTED))
    # 15.56° before the meshes' slack (space/collide.py SLACK), 14.28 on the 0.01 mm meshes' own bounds; the FAST
    # wall is the certificates' (space/drift.py: their bound less eps_i + eps_k: sound, so tighter): 12.91 with
    # every part certified at CHORD 0.1 (eps ≤ 0.145), 14.94 since a part certifies on its own collision mesh
    # (eps 0) unless a CERT 0.05 certificate halves it (7 of 254 parts keep one: twin/deflection.py LEANER)
    assert 14 < r["hi"][3] < 15.5, r["hi"][3]
    beyond = DISCONNECTED.copy()
    beyond[3] = 24.75
    Q = sp.platform()
    assert sp.check(Q, beyond, FAST)["stop"] is None  # on the wall's far side, the slice is feasible again
    assert r["why"]["hi"][3]  # but the interval stops at the wall between


def test_a_page_asks_for_ranges_and_alone_gets_them(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0)  # driven by hand, its thread never started
    s._apply({"type": "ranges", "pose": home().tolist()}, page=7)
    s._commands()  # inline: the gate answered already; the session hands it on
    got = [m for m in out if m.get("type") == "ranges"]
    assert len(got) == 1 and got[0]["to"] == 7 and np.allclose(got[0]["pose"], home())
    assert len(got[0]["lo"]) == 6 and got[0]["us"] > 0
    s._apply({"type": "ranges", "pose": [0, 0, 300, 0, 0, 0]}, page=8)  # far out of reach
    s._commands()
    far = [m for m in out if m.get("type") == "ranges" and m["to"] == 8]
    assert far and "refused" in far[0]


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


def test_project_many_is_project_per_platform(raw):
    """An RL batch's clamp: each platform projected as project alone would, each left at its pose; a
    malformed batch refused."""
    sp, _ = raw
    rng = np.random.default_rng(4)
    targets = home() + rng.normal(0, 1, (4, 6)) * [30, 30, 20, 10, 10, 15]
    starts = [home(), home() + [5, -8, 3, 2, -1, 6], home(), [0.0] * 6]  # each env from its own pose
    many, one = [sp.platform() for _ in targets], [sp.platform() for _ in targets]
    for P, s in zip(many + one, starts + starts):
        assert sp.check(P, s, FAST)["stop"] is None
    got = project_many(sp, many, targets)
    for n, (P, to) in enumerate(zip(one, targets)):
        want = project(sp, P, to)
        assert np.array_equal(got["pose"][n], want["pose"]) and got["u"][n] == want["u"]
        assert got["reached"][n] == (want["stop"] is None) and (got["stop"][n] is None) == (want["stop"] is None)
        assert np.array_equal(many[n].last(), P.last())
    assert not got["reached"].all(), "some targets are past the wall"
    with pytest.raises(ValueError):
        project_many(sp, many, targets[:2])
    before = [P.last() for P in many]
    with pytest.raises(ValueError):  # refused before any platform moves
        project_many(sp, many, np.vstack([targets[:3], [np.nan] * 6]))
    assert all(np.array_equal(P.last(), b) for P, b in zip(many, before))
    with pytest.raises(ValueError):
        project_many(sp, [many[0], many[0]], targets[:2])
    empty = project_many(sp, [], [])
    assert empty["pose"].shape == (0, 6) and empty["reached"].shape == (0,)
