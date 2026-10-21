"""rl/: the parts the pipeline's claims rest on, each against its reference."""

import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from balance.control import Balancer, ControlSpec, gains
from balance.estimator import G_MM
from rl.evaluate import summarize
from rl.fit import fit_dof, respond
from rl.kernels import RING, controls, expose, plate_local
from rl.policy import Actor, RLBalancer
from rl.replay import controls as controls_ref
from rl.tilt import PER, advance, pose_of

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())
K_GOLF = 0.4


def test_tilt_is_the_balancers_integrator():
    """rl/tilt.py advance + pose_of = balance/control.py Balancer._call_py's limits and pose, fed the same rate commands
    (the certification argument: the RL streams the Balancer's own pose family under its own limits)."""
    spec = replace(ControlSpec(), i_band=0.0, guard=0.0, tilt_max=11.3)  # no integral, no braking guard: w is −K·z alone
    c = np.array([0.0, 0.0, 72.87])
    bal = Balancer(K_GOLF, c, spec)
    bal.reset(0.0)
    K, scale = gains(spec), G_MM / (1 + K_GOLF)
    n, w = np.zeros(2), np.zeros(2)
    rng = np.random.default_rng(0)
    dt, t = 1 / 800, 0.0
    pos, vel = np.array([60.0, -40.0]), np.zeros(2)
    worst = 0.0
    for i in range(4000):
        t += dt
        if i % 50 == 0:
            vel = rng.normal(0, 300, 2)
        pos = pos + vel * dt
        est = {"ok": True, "pos": pos.copy(), "vel": vel.copy(), "bias": np.array([30.0, -20.0])}
        w_raw = -(K[1] * pos + K[2] * vel + K[3] * (bal.a + est["bias"]))  # _call_py's w before its limits
        a_cmd = w_raw / bal.w_cap
        pb = bal._call_py(t, est)
        advance(n, w, float(a_cmd[0]), float(a_cmd[1]), float(np.hypot(*pos)), dt, np.sin(np.radians(spec.tilt_max)),
                spec.slew, spec.lift, spec.s_min)
        pr = pose_of(n[0], n[1], c, np.zeros(6), np.empty(6))
        worst = max(worst, float(np.abs(n * scale - bal.a).max()) / scale, float(np.abs(pr - pb).max()))
    assert np.hypot(*bal.a) > 0.9 * bal.a_cap  # the run reaches the cap and its braking
    assert worst < 1e-6  # the same operations in other units (n vs mm/s²): rounding over 4000 ticks, 9e-8 seen


def test_respond_is_the_second_order_step():
    om, ze, dt = 300.0, 0.4, 5e-4
    x = respond(np.ones(400), dt, om, ze, 0.0, 0.0)
    t = dt * np.arange(400)
    wd = om * np.sqrt(1 - ze ** 2)
    ref = 1 - np.exp(-ze * om * t) * (np.cos(wd * t) + ze / np.sqrt(1 - ze ** 2) * np.sin(wd * t))
    assert np.abs(x - ref).max() < 1e-9
    u = np.r_[np.zeros(10), np.ones(390)]  # (respond holds u[0] before the record starts)
    xd = respond(u, dt, om, ze, 2e-3, 0.0)  # a step at sample 10, seen 4 samples late
    assert np.abs(xd[14:] - ref[:-14]).max() < 1e-9 and np.all(xd[:15] == 0)


def test_fit_dof_recovers_a_known_drive():
    rng, dt = np.random.default_rng(1), 5e-4
    runs = []
    for _ in range(2):
        u = np.repeat(rng.normal(0, 5, 160), 25)
        x = respond(u, dt, 320.0, 0.41, 1.9e-3, 0.0) + rng.normal(0, 1e-3, len(u))
        runs.append({"u": u[:, None], "x": x[:, None]})
    f = fit_dof(runs, 0)
    assert abs(f["omega"] - 320) < 1 and abs(f["zeta"] - 0.41) < 0.005 and abs(f["delay"] - 1.9e-3) < 2e-5


def test_summarize_pairs_the_draws():
    def t(kind, lqr, rl):
        return {"case": {"kind": kind}, "lqr": {"settle": lqr, "lost": False, "final_rms": 1.0},
                "rl": {"settle": rl, "lost": rl is None, "final_rms": 2.0}}
    s = summarize([t("offset", 0.5, 0.6), t("offset", 0.7, None), t("push", 0.9, 0.8)])
    assert s["all"]["lqr"]["ok"] == 3 and s["all"]["rl"]["ok"] == 2 and s["all"]["rl"]["lost"] == 1
    assert s["all"]["paired"] == {"rl_only": 0, "lqr_only": 1, "settle_diff_median": 0.0}
    assert s["offset"]["n"] == 2 and abs(s["push"]["paired"]["settle_diff_median"] + 0.1) < 1e-12


def test_actor_steps_as_the_env_does():
    """RLBalancer: the tilt advances every tick with the held action; a new action after every PER-th tick."""
    rng = np.random.default_rng(2)
    actor = Actor([(rng.normal(0, 0.5, (2, 14)), rng.normal(0, 0.1, 2))], law="x")
    rb = RLBalancer(actor, [0, 0, 72.87], 11.3)
    est = {"ok": True, "pos": np.array([20.0, 5.0]), "vel": np.array([-50.0, 10.0]), "bias": np.zeros(2), "sigma": 0.4}
    n, w, a = np.zeros(2), np.zeros(2), np.zeros(2)
    cap = np.sin(np.radians(11.3))
    for k in range(5 * PER):
        p = rb(k / 800, est)
        if k > 0:
            advance(n, w, float(a[0]), float(a[1]), float(np.hypot(*est["pos"])), 1 / 800, cap, 100.0, 0.5, 10.0)
        if (k + 1) % PER == 0:
            o = rb.obs(est)
            o[8:10], o[10:12], o[12:14] = n / cap, w / np.radians(100.0), a  # the state the decision saw (before it)
            a = actor(o[None].astype(np.float32).astype(np.float64))[0]  # as the env's float32 observation
            np.testing.assert_allclose(a, rb.a, atol=1e-6)
        np.testing.assert_allclose(p, pose_of(n[0], n[1], np.array([0, 0, 72.87]), np.zeros(6), np.empty(6)), atol=1e-12)


def test_actor_trained_on_another_law_is_refused():
    a = Actor([(np.zeros((2, 14)), np.zeros(2))], law="old")
    try:
        RLBalancer(a, [0, 0, 70], 11.3, law={"inputs": "new"})
    except RuntimeError as e:
        assert "retrain" in str(e)
    else:
        raise AssertionError("a stale actor was accepted")


def test_controls_kernel_is_the_replay_reference():
    rng = np.random.default_rng(3)
    B, per, sub, tick = 3, 8, 2, 1 / 800
    ring = rng.normal(0, 5, (B, RING, 6))
    tick0 = np.array([40, 57, 90])
    delays = rng.uniform(0, 3e-3, (B, 6))
    pidx, si = np.array([0, 1, 2, 5, 4, 3]), np.array([1e-3, 1e-3, 1e-3, np.pi / 180, np.pi / 180, np.pi / 180])
    out = controls(ring, tick0, per, sub, tick, delays, np.zeros((B, 2)), pidx, si, np.empty((B, per * sub, 6)))
    for e in range(B):
        sp = ring[e, np.arange(tick0[e] - 60, tick0[e] + per) % RING][:, pidx] * si[pidx]
        ref = controls_ref(sp, (tick0[e] - 60) * tick, tick, tick0[e] * tick, per * sub, tick / sub, delays[e])
        np.testing.assert_allclose(out[e], ref, rtol=0, atol=1e-12)


def test_expose_reads_the_ball_through_the_belief():
    """Without noise, bias or drops a frame's reading is plate_local of the ball in the plate the host believes in."""
    B, sub, tick = 2, 2, 1 / 800
    center, top, rb = np.array([0.0, 0.0, 148.57]), 43.0, 21.3
    ring = np.zeros((B, RING, 6))
    ring[:, :, 2], ring[:, :, 3], ring[:, :, 4] = 30.0, 2.0, -1.5
    states = np.zeros((B, 8 * sub, 20))
    states[:, :, 7:10] = [0.03, -0.01, 0.245]
    fq, fn = np.zeros((B, 16, 4)), np.zeros(B, np.int64)
    nexp = np.array([0.0021, 0.0051])
    z = np.zeros((B, 8, 2))
    expose(states, 1, np.zeros(B, np.int64), tick / sub, nexp, 120.0, np.full(B, 0.02), np.zeros(B), np.zeros(B),
           np.zeros((B, 2)), np.zeros(B), np.ones((B, 8)), 0.004, tick, ring, center, top, rb, z, fq, fn)
    assert (fn == 1).all()
    q = np.array([0.0, 0.0, 0.03, 0.0, np.radians(-1.5), np.radians(2.0), 0.03, -0.01, 0.245])
    ref = plate_local(q, center, top, rb, np.empty(3))
    np.testing.assert_allclose(fq[:, 0, 2:], np.tile(ref[:2], (B, 1)), atol=1e-12)
    np.testing.assert_allclose(fq[:, 0, 1] - fq[:, 0, 0], 0.02)


def test_fixture_law_is_a_fit_output():
    assert {"dofs", "inertia", "jq_abs_sum", "plate", "kf_lag", "machine"} <= set(LAW)
