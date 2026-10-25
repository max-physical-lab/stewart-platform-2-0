"""catching/shield.py: the shield never emits a pose outside the envelope (G1 gate 3), alone and through the Catch env's ticks."""

import json
from pathlib import Path

import numpy as np
import pytest

from catching.machine import wait_z
from catching.shield import CONE_CAP, Envelope, Shield
from catching.shieldkern import cap_at, cap_under, joints_ok, lean, legs_ok

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())
TOL = 1e-6


@pytest.fixture(scope="module")
def shield():
    return Shield(np.array([0, 0, wait_z(), 0, 0, 0.0]))


def _inside(sh: Shield, p: np.ndarray) -> None:
    th, phi = np.array([lean(*q[3:5]) for q in p]).T
    caps = np.array([cap_at(q[0], q[1], q[2], f, *sh.env.args()) for q, f in zip(p, phi)])
    assert (th <= caps + TOL).all(), f"tilt {th.max()} over its cap"
    assert (p[:, 0] >= sh.lim[0] - TOL).all() and (p[:, 0] <= sh.lim[1] + TOL).all()
    assert (p[:, 1] >= sh.lim[2] - TOL).all() and (p[:, 1] <= sh.lim[3] + TOL).all()
    assert (p[:, 2] >= sh.lim[4] - TOL).all() and (p[:, 2] <= sh.lim[5] + TOL).all()
    assert (np.abs(p[:, 5]) <= sh.lim[6] + TOL).all()
    cand, ok = np.empty((2, 6)), np.empty(6, np.bool_)
    assert all(joints_ok(q, sh.center, sh.K, sh.sel, sh.lo, sh.hi, cand, ok) for q in p), "a pose off the joints' range"
    assert all(legs_ok(q, sh.G) for q in p), "a pose past a rod joint's stop (space/limits.py)"


def test_random_actions_stay_inside(shield):
    rng = np.random.default_rng(0)
    p = np.column_stack([rng.uniform(-400, 400, (20000, 2)), rng.uniform(-300, 300, 20000), rng.uniform(-60, 60, (20000, 2)),
                         rng.uniform(-90, 90, 20000)])
    out, clip = shield.project(p)
    _inside(shield, out)
    assert (clip > 0).mean() > 0.9  # (the draw is mostly outside)


def test_adversarial_corners_and_edges(shield):
    """Every corner of the action box, the tilt's cap along and across the push, the stroke's ends, tiny overshoots."""
    ax = [(-1, 0, 1)] * 6
    span = np.array([120.0, 120.0, 63.0, CONE_CAP * 1.3, CONE_CAP * 1.3, 20.0])
    grid = np.array(np.meshgrid(*ax)).reshape(6, -1).T
    p = shield.base + grid * span
    p = np.vstack([p, p * (1 + 1e-9), shield.base + grid * span * 3])
    out, _ = shield.project(p)
    _inside(shield, out)
    th = np.radians(np.linspace(CONE_CAP - 0.01, CONE_CAP + 0.01, 41))
    for phi in np.linspace(0, 2 * np.pi, 13):  # along a push direction at the cap: roll, pitch from (θ, φ)
        pitch, roll = np.degrees(np.arcsin(np.sin(th) * np.cos(phi))), np.degrees(np.arcsin(-np.sin(th) * np.sin(phi)))
        q = np.tile(shield.base, (len(th), 1))
        q[:, 3], q[:, 4] = roll, pitch
        _inside(shield, shield.project(q)[0])


def test_projection_is_idempotent_and_leaves_inside_alone(shield):
    rng = np.random.default_rng(1)
    p = shield.base + rng.uniform(-1, 1, (4000, 6)) * [10, 10, 10, 2, 2, 0]
    out, clip = shield.project(p)
    assert np.allclose(out, p) and (clip == 0).all()  # a small stroke about the wait pose is inside (home.tilt certifies less the further off the axis: at 30 mm / 4° 15 % are not)
    p = shield.base + rng.uniform(-1, 1, (4000, 6)) * [200, 200, 100, 20, 20, 40]
    o1, _ = shield.project(p)
    o2, c2 = shield.project(o1)
    assert np.allclose(o1, o2) and (c2 == 0).all()


def test_the_envelope_is_one_interface(shield):
    """A table of another cap is a drop-in (home.tilt's layout): the same kernel, the tilt held to it."""
    sh = Shield(shield.base, Envelope.cone(3.0))
    q = np.tile(shield.base, (50, 1))
    q[:, 3] = np.linspace(0, 10, 50)
    out, _ = sh.project(q)
    assert np.hypot(out[:, 3], out[:, 4]).max() <= 3.0 + 1e-3 and lean(out[-1, 3], out[-1, 4])[0] <= 3.0 + 1e-6


def test_env_ticks_keep_every_setpoint_inside():
    """Random and adversarial actions through CatchEnv: every pose the drives were handed (the ring) is inside."""
    from rl.catchenv import SPAN, CatchEnv
    from rl.catchhost import RING
    from rl.dr import DRSpec

    env = CatchEnv(num_envs=16, law=LAW, dr=DRSpec(on=False), seed=0)
    env.reset(seed=0)
    rng = np.random.default_rng(2)
    for k in range(60):
        a = rng.uniform(-1, 1, (16, 6)) if k % 3 else np.sign(rng.uniform(-1, 1, (16, 6)))  # bang-bang half the time
        env.step(a)
        recent = env.ring[np.arange(16)[:, None], (env.tick0[:, None] - 1 - np.arange(env.per)[None]) % RING]
        _inside(env.shield, recent.reshape(-1, 6))
    assert SPAN[3] == SPAN[4] == 8.0  # home.tilt's ceiling (the cone's 11.27° is at home exactly)


def test_rod_joint_stop_and_flag_mode(shield):
    """The pose where the plant's drive 4 stalled (R1 of leg 4 at its −25.66° stop, G1 gate 1's traced case): the shield pulls it
    back inside; in flag mode it is left as it is and reported."""
    stall = np.array([[-4.5, -36.1, -3.7, 5.1, 0.5, 0.3]])
    assert not legs_ok(stall[0], shield.G)
    sh = Shield(shield.base, envelope=Envelope.cone())  # (home.tilt would also pull this pose in: 5.1° at 36 mm off the axis)
    out, clip = sh.project(stall)
    assert clip[0] > 0 and legs_ok(out[0], sh.G)
    out, clip, bad = Shield(shield.base, envelope=Envelope.cone(), flag=True).project(stall, bad=True)
    assert bad[0] == 1.0 and np.allclose(out, stall)


def _ref_cap(env: Envelope, p: np.ndarray) -> float:
    """The table's rule written out apart from the kernel: the least of the bracketing nodes in z, azimuth, d and of the push sectors (the pose's
    own, and the neighbour within 1° of the border); 0 outside; 8° ceiling (claude/tilt-guard)."""
    zs, azs, ds, cap = env.zs, env.azs, env.ds, env.cap
    x, y, z = p[:3]
    d = np.hypot(x, y)
    if z < zs[0] or z > zs[-1] or d > ds[-1]:
        return 0.0
    i = int(np.clip(np.searchsorted(zs, z) - 1, 0, len(zs) - 2))
    j = int((np.degrees(np.arctan2(y, x)) % 360.0) // (azs[1] - azs[0])) % len(azs)
    k0 = int(np.clip(np.searchsorted(ds, d, side="right") - 1, 0, len(ds) - 1))
    k1 = min(k0 + int(d > ds[k0]), len(ds) - 1)
    _, phi = lean(p[3], p[4])
    S = cap.shape[3]
    f = phi / (2 * np.pi / S)
    s0 = int(np.floor(f))
    fr = f - s0
    tol = np.radians(1.0) / (2 * np.pi / S)
    ss = {s0 % S, (s0 - 1 if fr < tol else s0 + 1 if fr > 1 - tol else s0) % S}
    return min(8.0, min(cap[a, b, k, s] for a in (i, i + 1) for b in (j, (j + 1) % len(azs)) for k in (k0, k1) for s in ss))


def test_home_tilt_between_nodes_above_home_and_at_home(shield):
    """Poses between the grid's nodes and above home (z > 30): the tilt out is within the least of the bracketing nodes and sectors, and
    within 8° everywhere, the certified home pose included (the shield's cap never reads the cone's point exception)."""
    rng = np.random.default_rng(3)
    n = 6000
    p = np.column_stack([rng.uniform(-40, 40, n), rng.uniform(-40, 40, n), rng.uniform(26, 85, n), rng.uniform(-12, 12, (n, 2)),
                         rng.uniform(-10, 10, n)])
    p[:n // 3, 2] = rng.uniform(30.2, 85, n // 3)  # above home
    out, _ = shield.project(p)
    th = np.array([lean(*q[3:5])[0] for q in out])
    ref = np.array([_ref_cap(shield.env, q) for q in out])
    assert (th <= ref + TOL).all() and (th <= 8.0 + TOL).all(), float((th - ref).max())
    assert 0.05 < (ref > 0).mean() and (th > 0.5).mean() > 0.02  # not vacuous: the table lets some tilt through and binds on others
    home = shield.env.hm[:3]
    at = np.array([[*home, 9.0, 0.0, 0.0]])  # exactly home the table reads Balance's cone (11.27°); the shield's continuous cap does not:
    assert lean(*shield.project(at)[0][0, 3:5])[0] <= 8.0 + TOL  # a point exception is a cliff (catching/shieldkern.py cap_under)


def test_no_pose_past_its_cap_after_the_joint_pull(shield):
    """400k random in-box poses (the G1 review's probe: 62 came out past the cap, by up to 5.35°, when a joint pull moved x, y, z): the cap
    and the joints alternate until both hold."""
    rng = np.random.default_rng(0)
    n = 400000
    z = shield.base[2]
    p = np.column_stack([rng.uniform(-120, 120, (n, 2)), rng.uniform(z - 63, z + 63, n), rng.uniform(-11.27, 11.27, (n, 2)), rng.uniform(-20, 20, n)])
    out, _ = shield.project(p)
    th, phi = np.array([lean(*q[3:5]) for q in out]).T
    caps = np.array([cap_at(q[0], q[1], q[2], f, *shield.env.args()) for q, f in zip(out, phi)])
    assert (th <= caps + TOL).all(), float((th - caps).max())
    assert (out[:, 5] == 0.0).all()  # yaw locked: home.tilt is certified at yaw 0
    _inside(shield, out[::40])


def test_the_enforced_cap_is_conservative(shield):
    """cap_under ≤ the table's least-of-brackets cap everywhere: random points, node and cell borders, sector borders ± SECTOR_TOL."""
    e = shield.env
    rng = np.random.default_rng(5)
    n = 200000
    z = np.where(rng.uniform(size=n) < 0.3, rng.choice(e.zs, n) + rng.choice([-1e-9, 0.0, 1e-9], n), rng.uniform(-20, 90, n))
    d = np.where(rng.uniform(size=n) < 0.3, rng.choice(e.ds, n) + rng.choice([-1e-9, 0.0, 1e-9], n), rng.uniform(0, 150, n))
    az = np.where(rng.uniform(size=n) < 0.3, np.radians(rng.choice(e.azs, n)), rng.uniform(0, 2 * np.pi, n))
    S = e.cap.shape[3]
    phi = np.where(rng.uniform(size=n) < 0.5, rng.integers(S, size=n) * 2 * np.pi / S + np.radians(rng.uniform(-1.5, 1.5, n)), rng.uniform(-np.pi, np.pi, n))
    x, y = np.abs(d) * np.cos(az), np.abs(d) * np.sin(az)
    for i in range(n):
        u = cap_under(x[i], y[i], z[i], phi[i], e.zs, e.azs, e.ds, shield.V)
        assert u <= cap_at(x[i], y[i], z[i], phi[i], *e.args()) + 1e-9, (x[i], y[i], z[i], phi[i])


def test_the_projection_is_continuous(shield):
    """Along random straight paths through the box the projected pose moves by a bounded multiple of the input's step (the old cap's cliffs:
    a 0.0006° input step gave a 1.99° tilt step, ~1600°/s at a 100 Hz policy's pace)."""
    rng = np.random.default_rng(6)
    z = shield.base[2]
    worst = 0.0
    for _ in range(60):
        a, b = (np.r_[rng.uniform(-120, 120, 2), rng.uniform(z - 63, z + 63, 1), rng.uniform(-11, 11, 2), 0.0] for _ in range(2))
        ts = np.linspace(0, 1, 4001)
        o, _ = shield.project(a + ts[:, None] * (b - a))
        tilt = np.array([lean(*q[3:5])[0] for q in o])
        step = np.linalg.norm((b - a) / np.r_[1, 1, 1, 0.1, 0.1, 1]) / 4000  # mm and 0.1° per mm
        worst = max(worst, np.abs(np.diff(tilt)).max() / step, np.abs(np.diff(o[:, :3], axis=0)).max() / step)
    assert worst < 60.0, worst  # (the tilt: 0.003° per 0.009 step; the joint pull along the line to base still steps ≤ 0.21 mm)


def test_feasibility_filter_keeps_the_drives_speed_and_the_shield():
    """Bang-bang and random actions with the filter (catching/slew.py guarded): every tick's setpoint inside, and the crank rate the drives'
    meter reads (rl/catchdrive.py: the linear crank map) under the F5 cap, across the step boundaries too."""
    from host.machine import RPM_MAX
    from rl.catchenv import CatchEnv
    from rl.catchhost import RING
    from rl.dr import DRSpec

    env = CatchEnv(num_envs=16, law=LAW, dr=DRSpec(on=False), seed=3, limits="off")
    env.reset(seed=3)
    conv = np.array([1e-3, 1e-3, 1e-3, *np.radians([1.0, 1.0, 1.0])])
    cap = RPM_MAX * 2 * np.pi / 60 / env.c["n_gear"]
    rng = np.random.default_rng(5)
    for k in range(60):
        env.step(rng.uniform(-1, 1, (16, 6)) if k % 2 else np.sign(rng.uniform(-1, 1, (16, 6))))
        ticks = (env.tick0[:, None] - 1 - np.arange(env.per + 1)[None]) % RING
        p = env.ring[np.arange(16)[:, None], ticks]
        _inside(env.shield, p.reshape(-1, 6))
        rate = np.abs(((p[:, :-1] - p[:, 1:]) * conv) @ env.jq.T).max(-1) / env.tick
        assert rate.max() <= cap, f"crank rate {rate.max() / cap:.2f}× the cap"


def test_cap_any_is_the_least_cap_under_over_every_push(shield):
    """Shield.cap_any (the pull-in's cap, catching/coslide.py) is cap_under's minimum over the push direction: the dense scan never goes below it."""
    e = shield.env
    rng = np.random.default_rng(11)
    P = np.zeros((300, 6))
    P[:, 2] = rng.uniform(5, 60, 300)
    r, az = rng.uniform(0, 100, 300), rng.uniform(0, 2 * np.pi, 300)
    P[:, 0], P[:, 1] = r * np.cos(az), r * np.sin(az)
    got = shield.cap_any(P)
    phis = np.linspace(-np.pi, np.pi, 721)
    for p, g in zip(P, got):
        scan = min(cap_under(p[0], p[1], p[2], f, e.zs, e.azs, e.ds, shield.V) for f in phis)
        assert g <= scan + 1e-9 and g >= scan - 0.05, (g, scan)


def test_shield_for_is_per_build(monkeypatch):
    """The planner worker's shield (catching/filtered.py shield_for) is the build's: a rebuild (a new assets stamp) gives a new one."""
    import catching.machine as m
    from catching.filtered import shield_for

    wait = np.asarray(m.assets()[1]["home"]["pose"], float).copy()
    wait[2] = wait_z()
    a = shield_for(wait)
    assert shield_for(wait) is a
    real = m.stamp
    monkeypatch.setattr(m, "stamp", lambda *x: real(*x) + (("rebuilt", 1),))
    b = shield_for(wait)
    assert b is not a and shield_for(wait) is b
