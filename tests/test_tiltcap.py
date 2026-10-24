"""catching/tiltcap.py on the built home.tilt (catching/tiltreach.py): the tick's plain-Python cap is the planners'
numpy one; the cap reads the push sector of the plate normal and never more than a bracketing node or sector (the
guard's too: nothing interpolated upward, nothing past the table's 8°); fit brings a pose within its cap by its tilt part alone; and poses within the caps are clear on the exact meshes (space/collide.py,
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


def _table_with(monkeypatch, cap: np.ndarray) -> None:
    """The planners' and the tick's table with `cap` (z × az × d × sector) in place of home.tilt's, on its grid."""
    T = dict(tiltcap._table())
    T.update(cap=cap, any=cap.min(axis=3, keepdims=True), lists=(list(T["z"]), cap.tolist()), M=(M := tiltcap._cells(cap)),
             Many=M.min(axis=3, keepdims=True))
    monkeypatch.setattr(tiltcap, "_T", [tiltcap.assets()[1], T])


def _flat(value: float = 8.0) -> np.ndarray:
    return np.full(tiltcap._table()["cap"].shape, value)


def _at(z=45.0, x=0.0, theta=0.0, push=0.0) -> np.ndarray:
    return balance_pose([x, 0.0, z, 0, 0, 0], np.zeros(3), theta, push)


def test_the_guards_cap_is_the_least_of_the_bracketing_nodes_never_interpolated_up(monkeypatch):
    """A 2° node beside 8° ones: between them the cap is 2° (trilinear read 5°: the guard let 3° past what the table
    proves), along z, along the ray (d) and around the azimuth."""
    T = tiltcap._table()
    cap = _flat()
    i, j, k = 9, 3, 4
    cap[i + 1, j, k, :] = 2.0
    _table_with(monkeypatch, cap)
    z, az, d = T["z"][i] + 0.5 * (T["z"][i + 1] - T["z"][i]), T["az"][j], T["d"][k]
    p = np.array([d * math.cos(math.radians(az)), d * math.sin(math.radians(az)), z, 0.0, 1.0, 0.0])
    assert tiltcap.cap1(p) == tiltcap.caps(p)[0] == 2.0
    q = p.copy()
    q[2], q[0], q[1] = T["z"][i] + 0.1, d * 1.04 * math.cos(math.radians(az)), d * 1.04 * math.sin(math.radians(az))
    assert tiltcap.cap1(q) == 2.0  # (the far z node is in the bracket however near the near one)
    far = p.copy()
    far[2] = T["z"][i] - 1.0  # a cell away: the 2° node is no longer a corner
    assert tiltcap.cap1(far) == 8.0


def test_fit_clamps_to_the_conservative_cap_not_the_trilinear_one(monkeypatch):
    T = tiltcap._table()
    cap = _flat()
    cap[9 + 1, 0, :, :] = 2.0
    _table_with(monkeypatch, cap)
    base = np.array([0.0, 0.0, T["z"][9] + 1.0, 0, 0, 0])
    pose = base + [0, 0, 0, 0, 6.0, 0]  # a 6° pitch: 5° read trilinear (it passed 3° too much)
    q, s, _ = tiltcap.fit(pose, base)
    assert s < 1 and tiltcap.lean1(q) <= 2.0 + tiltcap.TOL and tiltcap.lean1(q) > 1.5


def test_a_cap_at_the_tables_ceiling_is_a_bound_not_unlimited(monkeypatch):
    """The table proves 8° (CAP) and nothing past it: a 10° pose on an 8° node is clamped (it was let through as "at
    least 8°", the glide's Balance tilting to 9–12° where nothing certified it)."""
    base = np.array([0.0, 0.0, 45.0, 0, 0, 0])
    pose = base + [0, 0, 0, 0, 10.0, 0]
    assert tiltcap.cap1(pose) <= 8.0
    q, s, _ = tiltcap.fit(pose, base)
    assert s < 1 and tiltcap.lean1(q) <= 8.0 + tiltcap.TOL
    _table_with(monkeypatch, _flat(8.0))
    q, s, _ = tiltcap.fit(pose, base)
    assert s < 1 and tiltcap.lean1(q) <= 8.0 + tiltcap.TOL


def test_the_sector_of_a_pose_is_its_pushs(monkeypatch):
    """φ → pose → φ → sector round trip (balance/envelope.py tilt is certify_sector's convention): a table whose only
    low sector is k caps the poses pushing into k, from its first degrees to its last, and no other."""
    S = tiltcap._table()["S"]
    w = 360.0 / S
    for k in range(S):
        cap = _flat()
        cap[..., k] = 1.0
        _table_with(monkeypatch, cap)
        for off in (2.0, 0.5 * w, w - 2.0):
            push = k * w + off
            pose = _at(theta=3.0, push=push)
            phi = math.degrees(float(tiltcap.lean(pose[None])[1][0])) % 360.0
            assert phi == pytest.approx(push % 360.0, abs=1e-6)
            assert int(math.floor(math.radians(phi) / (2 * math.pi / S))) % S == k
            assert tiltcap.cap1(pose) == tiltcap.caps(pose)[0] == 1.0
        for other in (k - 1, k + 1):  # the neighbours' middles: 8
            assert tiltcap.cap1(_at(theta=3.0, push=(other + 0.5) * w)) == 8.0


def test_the_guards_cap_is_under_the_least_of_the_brackets_and_lipschitz():
    """g ≤ caps on poses all over the table (a pose in a cell has the cell's term at 0 distance), and no faster than
    SLOPE deg/mm along any straight path (the least of the brackets steps 8° → 0 at a cliff: ~1600°/s of command)."""
    P = _poses(600)
    assert (tiltcap.envelope(P) <= tiltcap.caps(P) + 1e-9).all()
    worst, step = 0.0, 0.05
    for p in _poses(120):
        v = RNG.normal(size=3)
        v /= np.linalg.norm(v)
        path = np.repeat(p[None], 300, axis=0)
        path[:, :3] += v * step * np.arange(300)[:, None]
        worst = max(worst, float(np.abs(np.diff(tiltcap.envelope(path))).max()) / step)
    assert worst <= tiltcap.SLOPE + 1e-6, worst


def test_across_a_cliff_the_cap_steps_and_the_guards_does_not(monkeypatch):
    """A cell row of 8° beside one of 0 (d node 4 and out): the least of the brackets steps from 8 to 0 over 1 mm,
    g falls SLOPE a mm over REACH/SLOPE of the 8° side (and is 0 in the 0 cell); a sector border and the table's
    edge do the same in push azimuth and at z."""
    T = tiltcap._table()
    k = 4
    cap = _flat()
    cap[:, :, k + 1:, :] = 0.0
    _table_with(monkeypatch, cap)
    xs = np.linspace(T["d"][k] - 12.0, T["d"][k] + 6.0, 721)
    path = np.array([[x, 0.0, 40.0, 0.0, 1.0, 0.0] for x in xs])
    g, c = tiltcap.envelope(path), tiltcap.caps(path)
    assert np.abs(np.diff(c)).max() == 8.0 and np.abs(np.diff(g)).max() / 0.025 <= tiltcap.SLOPE + 1e-6
    assert (g <= c + 1e-9).all() and g[0] == 8.0 and g[-1] == 0.0
    cap = _flat()
    cap[..., 3] = 0.0  # one push sector at 0: crossing its border at a constant pose
    _table_with(monkeypatch, cap)
    w = 360.0 / T["S"]
    pushes = np.linspace(3 * w - 20.0, 3 * w + 6.0, 521)
    path = np.array([balance_pose([20.0, 0.0, 40.0, 0, 0, 0], np.zeros(3), 3.0, ph) for ph in pushes])
    g = tiltcap.envelope(path)
    assert np.abs(np.diff(g)).max() / 0.05 <= tiltcap.SLOPE_PHI + 1e-6 and g.min() == 0.0 and g[0] > 7.0
    _table_with(monkeypatch, _flat())  # the edge of the table in z: a cell of 0 beyond
    zs = np.linspace(T["z"][-1] - 12.0, T["z"][-1] + 1.0, 391)
    g = tiltcap.envelope(np.array([[0.0, 0.0, z, 0.0, 1.0, 0.0] for z in zs]))
    assert np.abs(np.diff(g)).max() / (zs[1] - zs[0]) <= tiltcap.SLOPE + 1e-6 and g[0] == 8.0 and g[-1] == 0.0


def test_fit_leaves_a_pose_within_its_cap_alone_and_brings_the_rest_in():
    for p in _poses(60):
        base = np.array([*p[:3], 0, 0, 0])
        q, s, _ = tiltcap.fit(p, base)
        clamped = s < 1
        within = tiltcap.lean1(p) <= tiltcap.smooth1(p) + tiltcap.TOL
        assert clamped == (not within) and (not clamped or tiltcap.lean1(q) <= tiltcap.smooth1(q) + tiltcap.TOL)
        assert np.allclose(q[:3], p[:3]) or clamped
        if clamped and tiltcap.lean1(q) > 0:  # the direction kept
            assert math.atan2(q[3], q[4]) == pytest.approx(math.atan2(p[3], p[4]), abs=1e-9)


def test_the_clamps_rate_limits_hold_it_between_the_floor_and_the_ceiling_and_never_past_the_caps(monkeypatch):
    base = np.array([0.0, 0.0, 45.0, 0, 0, 0])
    pose = base + [0, 0, 0, 0, 4.0, 0]  # within its 8°: nothing to clamp
    assert tiltcap.fit(pose, base)[1:] == (1.0, 1.0)
    q, s, need = tiltcap.fit(pose, base, ceil=0.4)  # a ceiling holds it back (the way up)
    assert s == pytest.approx(0.4) and need == 1.0 and np.allclose(q, base + 0.4 * (pose - base))
    cap = _flat()
    cap[:, :, :, :] = 1.0  # the caps ask for less: the ceiling is no more than theirs
    _table_with(monkeypatch, cap)
    q, s, need = tiltcap.fit(pose, base, ceil=0.9)
    assert s == need < 0.3 and tiltcap.lean1(q) <= 1.0 + tiltcap.TOL
    q, s, need = tiltcap.fit(pose, base, floor=0.6)  # a floor holds it up (the way down: past the cap, by the caller's leave)
    assert s == 0.6 and need < 0.3 and tiltcap.lean1(q) == pytest.approx(0.6 * 4.0, rel=1e-3)
    q, s, need = tiltcap.fit(pose, base, floor=0.0)
    assert s == need and tiltcap.lean1(q) <= 1.0 + tiltcap.TOL
    _table_with(monkeypatch, _flat(0.0))  # a cap of 0: level
    q, s, need = tiltcap.fit(pose, base)
    assert s == need == 0.0 and np.array_equal(q, base)


def test_only_the_home_pose_itself_is_home():
    home = np.asarray(tiltcap.assets()[1]["home"]["pose"], float)
    assert tiltcap.at_home(home)
    for d in ([1e-3, 0, 0], [0, 1e-3, 0], [0, 0, 1e-3], [0, 0, -1e-3], [0, 0, 2.0], [3.0, 0, 0]):  # above, below, aside
        assert not tiltcap.at_home(home + [*d, 0, 0, 0])
    assert np.asarray(tiltcap.at_home(np.array([home, home + [0, 0, 1.0, 0, 0, 0]]))).tolist() == [True, False]


def test_a_missing_or_mismatched_table_raises(monkeypatch):
    ms = tiltcap.assets()[1]

    def with_home(**kw):
        home = {**ms["home"], **kw}
        monkeypatch.setattr(tiltcap, "assets", lambda: (None, {**ms, "home": {k: v for k, v in home.items() if v is not None}}))
        monkeypatch.setattr(tiltcap, "_T", [None, None])
    with_home(tilt=None)
    with pytest.raises(tiltcap.TableError, match="no home.tilt"):
        tiltcap.cap1(np.zeros(6))
    with_home(tilt={**ms["home"]["tilt"], "version": ms["home"]["tilt"]["version"] + 1})
    with pytest.raises(tiltcap.TableError, match="no home.tilt"):
        tiltcap.caps(np.zeros(6))
    with_home(lateral={**ms["home"]["lateral"], "z": ms["home"]["lateral"]["z"][1:]})  # rebuilt on another grid
    with pytest.raises(tiltcap.TableError, match="grid"):
        tiltcap.within(np.zeros((1, 6)))
    with_home(lateral={**ms["home"]["lateral"], "err": {"e": 9.0, "rho": 9.0}})
    with pytest.raises(tiltcap.TableError, match="grid"):
        tiltcap.fit(np.zeros(6), np.zeros(6))
    with_home(lateral=None)
    with pytest.raises(tiltcap.TableError, match="grid"):
        tiltcap.at_home(np.zeros(6))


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
    cap = float(tiltcap.envelope(np.array([0.0, 0.0, 84.0, 0.0, 1.0, 0.0]))[0])  # g (the plans read it); pitch: the normal toward +x
    assert 0.5 <= cap < 3.75, cap

    def tilt(deg):
        n = math.sin(math.radians(deg))
        return Path(0.0, 0.0).to(0.2, (n, 0, 0)).cruise(0.5), Path(0.0, 0.0).cruise(0.5), Path(0.0, 0.0).cruise(0.5)
    assert c._rates_ok(tilt(cap + 0.3), 0.0, 0.5, heave) is False
    assert c._rates_ok(tilt(cap - 0.2), 0.0, 0.5, heave) is True
