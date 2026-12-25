"""host/cal/prepfit.py: the prepare motion's level and leg check, on synthetic stills (a sound machine, a slipped belt, a mirrored
gyro axis, a jumped plate) built through the rig's FK. Each row must fail for its own reason."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation, Slerp

from core.rig import rig_of
from host.cal import imudyn as D, imucal, prepfit
from kin.crank import CrankIK
from space.scene import home_pose

HOME = home_pose()
IK = CrankIK(rig_of())
IDEAL = imucal.ideal(rig_of())
A, KA, KG = IDEAL.A, np.array([0.99, 1.01, 1.0]), np.array([1.02, 0.99, 1.01])
BA, BG = np.array([0.02, -0.01, 0.05]), np.radians([0.8, -1.2, 0.5])  # g, rad/s
LEVEL = np.radians([0.4, -0.3])
DT = 0.002  # s: the gyro samples' spacing
CENTRES = np.array([k * (prepfit.MOVE_S + prepfit.DWELL_S) + prepfit.MOVE_S + prepfit.DWELL_S / 2 for k in range(10)])


def _attitudes(slip_leg=None, slip_after=4, slip_rad=0.0, jump_rad=0.0, jump_after=4):
    """(true poses R, encoder poses R_enc, cranks Q) at the motion's stills."""
    poses = HOME + prepfit.POSES
    R = D.rotations(poses)
    Q = np.array([IK.solve(p) for p in poses])
    if slip_leg is not None:
        Q[slip_after + 1 :, slip_leg] += slip_rad
    R_enc = np.array([D.rotations(np.asarray(IK.forward(q, p), float)[None])[0] for q, p in zip(Q, poses, strict=True)])
    if jump_rad:  # (the plate turned against the encoders mid-motion: the truth jumped, the encoders did not)
        R[jump_after + 1 :] = Rotation.from_rotvec([jump_rad, 0.0, 0.0]).as_matrix() @ R[jump_after + 1 :]
    return R, R_enc, Q


def _samples(R, mirror=False, seed=3):
    """The gyro samples of the motion through attitudes R (per still): slerp moves, dwells still, the sensor's gain, bias, noise."""
    rng = np.random.default_rng(seed)
    seg = prepfit.MOVE_S + prepfit.DWELL_S
    ts = np.arange(0.0, len(R) * seg, DT)
    rots = []
    for t in ts:
        k = min(int(t // seg), len(R) - 1)
        u = (t - k * seg) / prepfit.MOVE_S
        if u >= 1.0:  # (the dwell after k's move: still at R[k]; k=0's move stays at R[0], it is home)
            rots.append(Rotation.from_matrix(R[k]))
        else:
            prev = R[k - 1] if k else R[0]
            s = Slerp([0.0, 1.0], Rotation.from_matrix(np.array([prev, R[k]])))
            rots.append(s([3 * u * u - 2 * u**3])[0])
    Rm = Rotation.concatenate(rots)
    rel = (Rm[:-1].inv() * Rm[1:]).as_rotvec() / DT
    w_plate = np.vstack([rel[0], (rel[:-1] + rel[1:]) / 2, rel[-1]])[: len(ts)] if len(rel) > 1 else rel
    w = KG * (w_plate @ A) + BG + rng.normal(0.0, 0.002, (len(ts), 3))
    if mirror:
        w[:, 0] = -w[:, 0]
    return ts, w


def synth(**kw):
    """`prepfit.fit`'s input from a synthetic motion: sound unless `slip_leg` (cranks slipped `slip_rad` after still `slip_after`),
    `mirror` (a gyro axis read backwards) or `jump_rad` (the plate turned against the encoders) says otherwise."""
    R, R_enc, Q = _attitudes(
        slip_leg=kw.get("slip_leg"),
        slip_after=kw.get("slip_after", 4),
        slip_rad=kw.get("slip_rad", 0.0),
        jump_rad=kw.get("jump_rad", 0.0),
        jump_after=kw.get("jump_after", 4),
    )
    rng = np.random.default_rng(1)
    up = np.einsum("nji,j->ni", R, Rotation.from_rotvec([*LEVEL, 0.0]).apply(D.EZ))
    F = KA * (up @ A) + BA + rng.normal(0.0, 3e-4, up.shape)
    t, w = _samples(R, mirror=kw.get("mirror", False))
    W = np.array([w[(t > c - 0.25) & (t < c + 0.25)].mean(0) for c in CENTRES])
    return {"R": R_enc, "F": F, "W": W, "Q": Q, "C": CENTRES, "t": t, "w": w, "why": []}


def run(**kw):
    return prepfit.fit(synth(**kw), A, KA, KG, IK, HOME)


def test_a_sound_machine_recovers_the_level_and_named_gains():
    out = run()
    assert out["why"] == [], out
    assert np.allclose(out["level_deg"], np.degrees(LEVEL), atol=0.1), out["level_deg"]
    assert max(abs(g - 1.0) for g in out["gains"]) < 0.05, out["gains"]
    assert max(out["turn_err_deg"]) < 0.5, out["turn_err_deg"]


def test_a_leg_slipped_five_degrees_of_crank_names_its_motor():
    out = run(slip_leg=2, slip_rad=np.radians(5.0))
    assert out["slipped"], out
    assert out["worst_leg"] == 2 and "motor 3" in "; ".join(out["why"]), out


def test_a_mirrored_gyro_axis_fails():
    out = run(mirror=True)
    assert out["why"], out


def test_a_three_degree_jump_against_the_encoders_fails():
    out = run(jump_rad=np.radians(3.0), jump_after=4)
    assert out["why"], out


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"slip_leg": 0, "slip_rad": np.radians(5.0)}, "motor 1"),
        ({"slip_leg": 5, "slip_rad": np.radians(5.0)}, "motor 6"),
    ],
)
def test_the_slipped_leg_is_named_whichever_it_is(kw, why):
    out = run(**kw)
    assert out["slipped"] and why in "; ".join(out["why"]), out


def test_a_slip_past_one_degree_but_under_two_is_named():
    """The bar between the sound machine (≤ 0.32°) and a slipped belt (5° of crank ≥ 2.17°): a turn error in (1°, 2°) slips."""
    out = run(slip_leg=2, slip_rad=np.radians(3.0))
    assert out["slipped"] and out["worst_leg"] == 2, out
    assert 1.0 < max(out["turn_err_deg"]) < 2.0, out["turn_err_deg"]


def test_the_halves_are_the_motions_two_halves_not_the_first_three_stills():
    """An accelerometer bias step after still 2: the designed halves (0-4, 5-9) disagree on their levels, so the fit is kept out."""
    got = synth()
    got["F"][3:] += [0.03, 0.0, 0.0]
    out = prepfit.fit(got, A, KA, KG, IK, HOME)
    assert any("halves" in w for w in out["why"]), out
    assert not out["slipped"]


def _pose_at(t):
    poses = HOME + prepfit.POSES
    seg = prepfit.MOVE_S + prepfit.DWELL_S
    out = []
    for x in np.atleast_1d(t):
        k = min(int(x // seg), len(poses) - 1)
        u = min(max((x - k * seg) / prepfit.MOVE_S, 0.0), 1.0)
        prev = poses[k - 1] if k else poses[0]
        out.append(prev + (poses[k] - prev) * (3 * u * u - 2 * u**3))
    return np.array(out)


def _motion(drop=None):
    """`prepfit.stills`' input of one played motion: a run stub (ticks, setpoints, encoder reads with the move's tail still
    settling at every dwell's head), the IMU samples (the head's specific force spiked likewise), one interval dropped if asked."""
    tick_t = np.arange(0.0, 16.0, 0.02)
    setpoint = _pose_at(tick_t)
    q = np.array([IK.solve(p) for p in setpoint])
    seg = prepfit.MOVE_S + prepfit.DWELL_S
    heads = [(0.0, 0.25)] + [(k * seg + prepfit.MOVE_S, k * seg + prepfit.MOVE_S + 0.25) for k in range(1, 10)]
    for lo, hi in heads:
        q[(tick_t >= lo) & (tick_t < hi), 0] += 0.15
    run = SimpleNamespace(tick_t=tick_t, setpoint=setpoint, reads=lambda leg: (tick_t, q[:, leg]))
    R = D.rotations(HOME + prepfit.POSES)
    t, w = _samples(R)
    up = np.einsum("nji,j->ni", D.rotations(_pose_at(t)), Rotation.from_rotvec([*LEVEL, 0.0]).apply(D.EZ))
    f = KA * (up @ A) + BA
    for lo, hi in heads:
        f[(t >= lo) & (t < hi)] += [0.1, 0.0, 0.0]
    if drop is not None:
        keep = ~((t >= drop[0]) & (t < drop[1]))
        t, f, w = t[keep], f[keep], w[keep]
    return run, t, t.copy(), f, w


def test_the_still_window_skips_its_head_for_encoders_and_imu_alike():
    got = prepfit.stills(*_motion(), IK, None)
    assert got["why"] == [], got["why"]
    out = prepfit.fit(got, A, KA, KG, IK, HOME)
    assert out["why"] == [], out
    assert np.allclose(out["level_deg"], np.degrees(LEVEL), atol=0.15), out["level_deg"]


@pytest.mark.parametrize(
    ("drop", "why"),
    [
        ((15.4, 16.01), "9 stills found"),
        ((6.7, 7.0), "gap in the IMU stream"),
        ((14.7, 15.8), "gap in the IMU stream"),  # (over the middle of the last still)
    ],
)
def test_a_missing_dwell_or_a_hole_in_the_stream_is_not_measured(drop, why):
    got = prepfit.stills(*_motion(drop=drop), IK, None)
    assert why in "; ".join(got["why"]), got["why"]
