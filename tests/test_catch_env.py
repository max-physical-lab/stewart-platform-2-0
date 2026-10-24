"""rl/catchenv.py and its parts: the contract, the camera's decode, the plant's impact map in the RL step, the drive meters."""

import json
from pathlib import Path

import numpy as np
import pytest

from balance.ball import BALLS
from rl.catchenv import CatchEnv
from rl.catchobs import ACTOR, CRITIC
from rl.dr import DRSpec
from rl.impacts import routh

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def _env(n=8, seed=0, **kw):
    return CatchEnv(num_envs=n, law=LAW, dr=kw.pop("dr", DRSpec()), seed=seed, **kw)


def test_contract_and_determinism():
    runs = []
    for _ in range(2):
        env = _env(8, seed=4)
        o, _ = env.reset(seed=4)
        assert o.shape == (8, ACTOR + CRITIC) and o.dtype == np.float32
        rng, outs = np.random.default_rng(0), []
        for _ in range(30):
            o, r, te, tr, info = env.step(rng.uniform(-0.3, 0.3, (8, 6)))
            assert r.shape == (8,) and te.dtype == bool and not tr.any() and np.isfinite(o).all() and np.isfinite(r).all()
            outs.append(o)
        runs.append(np.array(outs))
    assert np.array_equal(runs[0], runs[1])  # same seed, same stream (the kernels' threads do not reorder anything)


def test_nonfinite_action_raises():
    env = _env(2)
    env.reset(seed=0)
    with pytest.raises(ValueError):
        env.step(np.array([[np.nan] * 6, [0.0] * 6]))


def test_episode_ends_report_and_autoreset():
    env = _env(8, seed=1, episode_s=0.5)
    env.reset(seed=1)
    seen = 0
    for _ in range(60):
        o, r, te, tr, info = env.step(np.zeros((8, 6)))
        if "episode" in info:
            ep = info["episode"]
            seen += len(ep["id"])
            assert set(np.unique(ep["why"])) <= {0, 1, 2, 3} and "final_obs" in info and len(info["final_idx"]) == len(ep["id"])
            assert (r[info["final_idx"]] <= 1.0).all()
    assert seen >= 8


def test_camera_decode_of_a_ball_at_rest():
    """A ball resting on a level plate, no noise: the decoded world point is the ball's centre within the belief's error."""
    env = _env(2, dr=DRSpec(on=False), capture=False)
    cases = [{"ball": "golf", "xy": [30.0, 20.0], "h": 0.0, "v": [0.0, 0.0]}, {"ball": "pingpong", "xy": [-40.0, 10.0], "h": 0.0, "v": [0.0, 0.0]}]
    env.reset_cases(cases, [BALLS["golf"], BALLS["pingpong"]], {"latency": np.full(2, 0.02), "noise_px": np.zeros(2), "level": np.zeros((2, 2))})
    for _ in range(12):
        env.step(np.zeros((2, 6)))
    for e in range(2):
        f = env.hist[e, -1]
        assert f[1] > 0
        truth = env.world.state(e)[0][6:9] * 1e3
        assert np.abs(f[5:8] - truth).max() < 2.0, (f[5:8], truth)


@pytest.mark.parametrize("ball", ["golf", "pingpong"])
def test_the_step_uses_the_plants_impact_map(ball):
    """A thrown ball's first bounce on the level plate at rest leaves as balance/impact.py's Routh–Coulomb law says (the
    old RL step removed 0.2–0.3 of the slip, this one all of it): the outgoing velocity within 5 % of the incoming."""
    env = _env(1, dr=DRSpec(on=False), policy_hz=800)
    env.reset_cases([{"ball": ball, "xy": [-40.0, 0.0], "h": 150.0, "v": [900.0, 0.0]}], [BALLS[ball]],
                    {"latency": np.full(1, 0.02), "noise_px": np.full(1, 0.3), "level": np.zeros((1, 2))})
    rows = []
    for _ in range(400):
        env.step_pose(np.tile(env.wait, (1, 1)))
        qp, qv = env.world.state(0)
        gap = env._truth(np.array([0]))[1][0]
        rows.append((gap, qv[6:9].copy(), qv[9:12].copy()))
        if len(rows) > 5 and rows[-1][1][2] > 0.2 and rows[-1][0] > 0.5 and rows[-2][0] < 0.5:
            break
    pre = next(i for i in range(len(rows) - 1, -1, -1) if rows[i][0] > 1.0 and rows[i][1][2] < -0.3)
    post = len(rows) - 1
    v_in, w_in = rows[pre][1], rows[pre][2]
    v_exp, _ = routh(v_in, np.array([0.0, 0.0, 0.0]) + w_in, ball)
    assert np.abs(rows[post][1] - v_exp).max() < 0.05 * np.linalg.norm(v_in) + 0.03, (rows[post][1], v_exp)


def test_step_sat_is_cascade_drive_step():
    from rl import cascade
    from rl.catchdrive import step_sat

    c = cascade.constants(LAW)
    rng = np.random.default_rng(0)
    q1, qd1 = np.zeros(6), np.zeros(6)
    q2, qd2 = np.zeros(6), np.zeros(6)
    qdd1, qdd2, tau = np.zeros(6), np.zeros(6), np.empty(6)
    sat = 0
    for _ in range(300):
        r = rng.uniform(-0.6, 0.6, 6)
        cascade.drive_step(q1, qd1, qdd1, r, 1e-4, c["kp"], c["kv"], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], c["minv"], c["g"], c["n_gear"], c["j0"])
        s, _ = step_sat(q2, qd2, qdd2, r, 1e-4, c["kp"], c["kv"], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], c["minv"], c["g"], c["n_gear"], c["j0"], tau)
        sat += s
    assert np.array_equal(q1, q2) and np.array_equal(qd1, qd2) and sat > 0


def test_limit_meters_trip_on_a_violent_policy_and_not_a_calm_one():
    env = _env(8, seed=2, dr=DRSpec(on=False))
    env.reset(seed=2)
    from rl.catchdrive import FL_VOVER, FL_VRPM, FL_VSAT

    rng = np.random.default_rng(0)
    for _ in range(40):
        env.step(np.zeros((8, 6)))
    assert env.lim[:, [FL_VSAT, FL_VOVER, FL_VRPM]].sum() == 0
    env.reset(seed=3)
    env.limits = "off"
    for k in range(60):
        env.step(np.sign(rng.uniform(-1, 1, (8, 6))) * (k % 2 * 2 - 1))
    assert env.lim[:, [FL_VSAT, FL_VOVER, FL_VRPM]].sum() > 0


def test_rate_leak_and_alive():
    env = _env(2, leak=3.0, alive=1.0)
    env.reset(seed=0)
    bias = np.zeros((2, 6))
    bias[:, 0] = 0.1  # x
    r = 0.0
    for _ in range(60):
        _, r, te, _, _ = env.step(bias)
        assert not te.any()
    held = (env.u[:, 0] - env.wait[0]) / 120.0
    assert np.allclose(held, 0.1 * 12.0 / 3.0 * (1 - (1 - 3.0 / 100) ** 60), atol=1e-6)  # the leaky integrator's closed form, a bound not a ramp
    assert held[0] < 0.4 and np.allclose(r, 1.0 / 400, atol=1e-4)  # alive/steps while in play


def test_episode_ends_at_capture():
    """A ball resting on the level plate within REST_R of the balancer's target is caught (catching/trial.py's rest: on the plate, near the
    target, its speed over REST_AVG low) after CAPTURE_S: the episode ends there, a success; with `capture` off it runs to the time limit
    (a success: on the plate). One resting 36 mm off the target is never caught, and at the time limit it is no success (capture on)."""
    draws = {"latency": np.full(1, 0.02), "noise_px": np.zeros(1), "level": np.zeros((1, 2))}
    lens = {}
    for xy, on in (([2.0, 1.0], True), ([2.0, 1.0], False), ([30.0, 20.0], True)):
        env = _env(1, dr=DRSpec(on=False), capture=on, episode_s=1.0)
        env.reset_cases([{"ball": "golf", "xy": xy, "h": 0.0, "v": [0.0, 0.0]}], [BALLS["golf"]], draws)
        for k in range(1, 101):
            _, r, te, _, info = env.step(np.zeros((1, 6)))
            if te[0]:
                lens[(xy[0], on)] = (k, bool(info["episode"]["success"][0]), float(r[0]))
                break
    assert lens[(2.0, True)][1] and lens[(2.0, True)][2] >= 1.0 - 1e-6 and 10 <= lens[(2.0, True)][0] < 40  # 0.1 s rest after the 50 ms window
    assert lens[(2.0, False)][0] == 100 and lens[(2.0, False)][1]
    assert lens[(30.0, True)][0] == 100 and not lens[(30.0, True)][1]


def test_the_actor_sees_no_privileged_draw():
    """Change what the host cannot know (the ball's e, μ, e_x, Cd; the camera's latency and noise; the drives' scales; the hidden level with the
    encoders reading the same) with the history kept: the actor's columns are unchanged, the critic's are not."""
    env = _env(4, seed=7)
    env.reset(seed=7)
    rng = np.random.default_rng(1)
    for _ in range(25):
        env.step(rng.uniform(-0.3, 0.3, (4, 6)))
    idx = np.arange(4)
    o0 = env._obs(idx)
    env.crit[:] = env.crit * 1.3 + 0.05
    env.ep.latency[:] += 0.01
    env.ep.noise_px[:] += 0.4
    env.ep.drive[:] *= 1.1
    d = np.array([0.7, -0.4])
    env.ep.level[:] += d
    off = np.zeros((4, 6))
    off[:, 3:5] = np.radians(d)  # the reads' pose moves with the level: the encoders read q·jx less the level, the same as before
    env.enc.q[:] += off @ env.jq.T
    o1 = env._obs(idx)
    assert np.allclose(o1[:, :ACTOR], o0[:, :ACTOR], atol=1e-6)
    assert not np.allclose(o1[:, ACTOR:], o0[:, ACTOR:])
