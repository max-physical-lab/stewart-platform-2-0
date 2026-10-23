"""catching/tiltcap.py on the built home.tilt (catching/tiltreach.py): the tick's plain-Python cap is the planners'
numpy one; the cap reads the push sector of the plate normal and never more than a bracketing node; fit brings a
pose within its cap by its tilt part alone; and poses within the caps are clear on the exact meshes (space/collide.py,
nominal: the table certifies the error ball at its nodes, here the interpolation between them is sampled)."""

import math

import numpy as np
import pytest

from balance.envelope import balance_pose
from catching import tiltcap

RNG = np.random.default_rng(11)


def _poses(n: int, tilt: float = 8.0) -> np.ndarray:
    T = tiltcap._table()
    z = RNG.uniform(T["z"][0] - 5, T["z"][-1] + 5, n)
    d, az = RNG.uniform(0, 130, n), RNG.uniform(0, 360, n)
    out = []
    for i in range(n):
        base = [d[i] * math.cos(math.radians(az[i])), d[i] * math.sin(math.radians(az[i])), z[i], 0, 0, 0]
        out.append(balance_pose(base, np.zeros(3), RNG.uniform(0, tilt), RNG.uniform(0, 360)))
    return np.array(out)


def test_the_ticks_cap_is_the_planners():
    P = _poses(400)
    assert np.array_equal(tiltcap.caps(P), np.array([tiltcap.cap1(p) for p in P]))
    assert np.allclose(tiltcap.lean(P)[0], [tiltcap.lean1(p) for p in P])


def test_a_node_reads_its_own_sector_and_no_more():
    T = tiltcap._table()
    i, j, k = len(T["z"]) // 2, 2, 1
    z, az, d = T["z"][i], T["az"][j], T["d"][k]
    base = [d * math.cos(math.radians(az)), d * math.sin(math.radians(az)), z, 0, 0, 0]
    for s in range(T["S"]):
        push = (s + 0.5) * 360.0 / T["S"]
        got = tiltcap.caps(balance_pose(base, np.zeros(3), 1.0, push))[0]
        assert got <= T["cap"][i, j, k, s] + 1e-12


def test_the_guards_cap_is_continuous_and_at_the_nodes_the_tables():
    T = tiltcap._table()
    base = np.array([0.0, 0.0, 30.0, 0.0, 1.0, 0.0])
    for z in np.linspace(T["z"][0] + 0.1, T["z"][-1] - 0.1, 7):
        for d in (0.0, 4.0, 20.0, 47.0):
            p, q = base.copy(), base.copy()
            p[0], p[2], q[0], q[2] = d, z, d + 0.01, z + 0.01
            assert abs(tiltcap.cap1_smooth(p) - tiltcap.cap1_smooth(q)) < 0.05  # (8° over a 2.5 mm cell: ≤ 0.04°)
    i, k = 9, 4  # a node: its own value
    p = base.copy()
    p[0], p[2] = T["d"][k], T["z"][i]
    assert tiltcap.cap1_smooth(p) == pytest.approx(T["cap"][i, 0, k, 0])


def test_fit_scales_the_tilt_alone_into_the_cap():
    for p in _poses(60):
        base = np.array([*p[:3], 0, 0, 0])
        q, clamped = tiltcap.fit(p, base)
        assert tiltcap.lean1(q) <= tiltcap.cap1_smooth(q) + tiltcap.TOL or tiltcap.cap1_smooth(q) >= tiltcap.top()
        assert np.allclose(q[:3], p[:3]) and clamped == (tiltcap.top() > tiltcap.cap1_smooth(p) and tiltcap.lean1(p) > tiltcap.cap1_smooth(p) + tiltcap.TOL)
        if clamped and tiltcap.lean1(q) > 0:  # the direction kept
            assert math.atan2(q[3], q[4]) == pytest.approx(math.atan2(p[3], p[4]), abs=1e-9)


def test_poses_within_the_caps_are_clear_on_the_meshes():
    from space.collide import Collider
    from space.platform import Placement, Platform
    from space.scene import load_scene

    sc = load_scene()
    C, P, place = Collider(sc), Platform(sc.rig), Placement(sc.rig)
    cand = _poses(3000)
    c = tiltcap.caps(cand)
    th = tiltcap.lean(cand)[0]
    ok = cand[(c > 0.5) & (th <= c)]
    assert len(ok) >= 150
    bad = []
    for p in ok[:150]:
        P.reset()
        r = P.solve(p)
        if not r.ok or C.check(place.pose_state(r))["collisions"]:
            bad.append(p.round(2).tolist())
    assert not bad, bad[:3]


def test_steers_plan_check_keeps_to_the_cap():
    """catching/steer.py _rates_ok: a held tilt past the cap where the plate stands is refused, one under it passes
    (at z 84 on the centre line home.tilt allows ~3°, under steer's 4°)."""
    from typing import Any

    from catching.steer import SteerCatch
    from catching.traj import Path

    c: Any = SteerCatch.__new__(SteerCatch)
    c.slid, c.xs, c.ys, c.u_after, c.aim, c.stats = None, None, None, [], None, {}
    heave = Path(84.0, 0.0).cruise(0.5)
    cap = float(tiltcap.caps(np.array([0.0, 0.0, 84.0, 0.0, 1.0, 0.0]))[0])  # pitch: the normal toward +x
    assert 0.5 <= cap < 3.75, cap

    def tilt(deg):
        n = math.sin(math.radians(deg))
        return Path(0.0, 0.0).to(0.2, (n, 0, 0)).cruise(0.5), Path(0.0, 0.0).cruise(0.5), Path(0.0, 0.0).cruise(0.5)
    assert c._rates_ok(tilt(cap + 0.3), 0.0, 0.5, heave) is False
    assert c._rates_ok(tilt(cap - 0.2), 0.0, 0.5, heave) is True
