"""rl/shield.py: the shield never emits a pose outside the envelope (G1 gate 3), alone and through the Catch env's ticks."""

import json
from pathlib import Path

import numpy as np
import pytest

from catching.machine import wait_z
from rl.shield import CONE_CAP, Envelope, Shield
from rl.shieldkern import cap_at, joints_ok, lean, legs_ok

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
    p = shield.base + rng.uniform(-1, 1, (4000, 6)) * [10, 10, 10, 2, 2, 3]
    out, clip = shield.project(p)
    assert np.allclose(out, p) and (clip == 0).all()  # a small stroke about the wait pose is inside (home.tilt certifies less the further off the axis: at 30 mm / 4° 15 % are not)
    p = shield.base + rng.uniform(-1, 1, (4000, 6)) * [200, 200, 100, 20, 20, 40]
    o1, _ = shield.project(p)
    o2, c2 = shield.project(o1)
    assert np.allclose(o1, o2) and (c2 == 0).all()


def test_the_envelope_is_one_interface(shield):
    """A table of another cap is a drop-in (home.tilt's layout): the same kernel, the tilt held to it."""
    env = Envelope(np.array([-18.0, 88.0]), np.array([0.0, 180.0]), np.array([0.0, 200.0]), np.full((2, 2, 2, 4), 3.0))
    sh = Shield(shield.base, env)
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
    assert SPAN[3] >= CONE_CAP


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
    within 8° anywhere but the certified home pose itself (a 1 µm step off it is the table's again)."""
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
    at = np.array([[*home, 9.0, 0.0, 0.0]])
    assert np.allclose(shield.project(at)[0], at)  # exactly home: Balance's cone (11.27°)
    off = at.copy()
    off[0, 0] += 1e-3
    assert lean(*shield.project(off)[0][0, 3:5])[0] <= 8.0 + TOL
