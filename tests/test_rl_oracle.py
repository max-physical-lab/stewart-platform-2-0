"""rl/oracle.py against the cases with a closed form."""

import numpy as np

from rl.oracle import DT, G, Authority, Ball, causal, grid, solve

FAST = Authority.iso(cap=10.0, W=1e4, Wdot=1e7, P=0.0, V=0.0, A=0.0)  # tilt at once, no translation
GRIP = Ball(mu=10.0)  # no slip limit


def test_still_ball_keeps_the_whole_radius():
    z = np.zeros((100, 3))
    assert abs(solve(z, z, [0, 0], [0, 0], FAST, GRIP)["m"] - 140.0) < 1e-6


def test_impulse_stops_in_v2_over_2a():
    """A kick Δv at t = 0 rolls on at v = Δv/(1 + k): the best is full tilt against it at once, stopping in
    v²/(2a), a = g·sin(cap)/(1 + k); on the grid the tilt starts within the kick's step (≤ v·DT/2 of travel)."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[0, 0] = 500.0
    v = 500.0 / 1.4
    a = G * np.sin(np.radians(10.0)) / 1.4
    m = solve(z, k, [0, 0], [0, 0], FAST, GRIP)["m"]
    assert 140 - v * v / (2 * a) - v * DT <= m <= 140 - v * v / (2 * a) + 1.0


def test_foreknowledge_prepositions():
    """The oracle knows the kick is coming: it moves the ball upstream first, beating the reactive v²/(2a)."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[50, 0] = 500.0
    a, v = G * np.sin(np.radians(10.0)) / 1.4, 500.0 / 1.4
    assert solve(z, k, [0, 0], [0, 0], FAST, GRIP)["m"] > 140 - v ** 2 / (2 * a) + 20


def test_steady_push_beyond_the_tilt_is_infeasible():
    """A constant push larger than the tilt's g·sin(cap)/(1 + k) cannot be held without translation authority."""
    z = np.zeros((200, 3))
    acc = z.copy()
    acc[:, 0] = 1.2 * G * np.sin(np.radians(10.0)) / 1.4
    assert solve(acc, z, [0, 0], [0, 0], FAST, GRIP)["m"] < 0


def test_grid_averages_and_sums():
    acc, kick = np.arange(64 * 3, dtype=float).reshape(64, 3), np.ones((64, 3))
    a, k = grid(acc, kick, rate=800.0)
    assert a.shape == (4, 3) and np.allclose(a[0], acc[:16].mean(0)) and np.allclose(k, 16)


def test_causal_oracle_cannot_preposition():
    """Event-causal: the same kick at 1 s is met only when it lands, so the margin is the reactive v²/(2a) again."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[50, 0] = 500.0
    a, v = G * np.sin(np.radians(10.0)) / 1.4, 500.0 / 1.4
    m = causal(z, z, k, [0, 0], [0, 0], FAST, GRIP)["m"]
    assert 140 - v ** 2 / (2 * a) - v * DT <= m <= 140 - v ** 2 / (2 * a) + 1.0


def test_env_and_oracle_agree_on_an_impulse():
    """The env applies an impulse as m·Δv over one substep at the ball's centre (rl/forcing.py): the ball slides,
    friction turns it into rolling at Δv/(1 + k). The oracle's plan on a held plate carries the same velocity."""
    import json
    from pathlib import Path

    from rl.disturb import draw
    from rl.dr import DRSpec
    from rl.env import POLICY_HZ, PoseEnv
    from rl.frontier import Serve

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    lv = draw(np.random.default_rng(0), 1, 0.0, 2.0)
    lv.imp_t[:], lv.imp_dv[:] = np.inf, 0.0
    lv.imp_t[0, 0], lv.imp_dv[0, 0] = 0.3, (300.0, 0.0, 0.0)
    lv.push_t0[:], lv.push_t1[:], lv.x0[:], lv.v0[:] = np.inf, np.inf, 0.0, 0.0
    env = PoseEnv(1, law, DRSpec(on=False), seed=0, episode_s=2.0, teacher=Serve(lv))
    env.reset(seed=0)
    xs = []
    for _ in range(int(0.9 * POLICY_HZ)):
        env.step(np.zeros((1, 6)))
        xs.append(env._truth(np.arange(1))[0][0, 0])
    v_env = np.polyfit(np.arange(60, 90) / POLICY_HZ, xs[60:90], 1)[0]  # 0.6–0.9 s: rolling again
    k_ball = env.ball.k
    hold = Authority.iso(cap=0.0, W=0.0, Wdot=0.0, P=0.0, V=0.0, A=0.0)
    kick = np.zeros((50, 3))
    kick[0, 0] = 300.0
    r = solve(np.zeros((50, 3)), kick, [0, 0], [0, 0], hold, Ball(k=k_ball))
    v_oracle = float(r["v"][10, 0])
    assert abs(v_oracle - 300.0 / (1 + k_ball)) < 1e-6
    assert abs(v_env - v_oracle) < 0.05 * v_oracle, (v_env, v_oracle)  # rolling resistance and the slip's ms


def _eventful(n=4, seed=3):
    """Short levels (2 s) with three impulses and a push each: the causal oracle chains four pieces."""
    from rl.disturb import draw

    rng = np.random.default_rng(seed)
    lv = draw(rng, n, 1.5, 2.0, families=("impulse", "push"))
    lv.imp_t[:] = np.inf
    lv.imp_t[:, :3] = [0.3, 0.8, 1.3]
    a = rng.uniform(0, 2 * np.pi, (n, 3))
    lv.imp_dv[:, :3] = np.stack([450 * np.cos(a), 450 * np.sin(a), np.zeros((n, 3))], -1)
    lv.push_t0[:], lv.push_t1[:] = np.inf, np.inf
    lv.push_t0[:, 0], lv.push_t1[:, 0] = 0.5, 1.0
    return lv


AU = Authority.iso(cap=8.0, W=13.0, Wdot=1000.0, P=12.0, V=2000.0, A=1e5)


def test_causal_labels_do_not_depend_on_the_solver(monkeypatch):
    """Without the tie-break the margin-optimal plan is not unique and the next piece starts where the solver's
    vertex left it; with it, simplex and interior point give one label."""
    from rl import oracle
    from rl.bank import label_levels

    lv = _eventful()
    got = {}
    for meth in ("highs-ds", "highs-ipm"):
        monkeypatch.setattr(oracle, "METHOD", meth)
        got[meth] = label_levels(lv, AU, Ball(), 2.0)
    np.testing.assert_allclose(got["highs-ds"], got["highs-ipm"], atol=1e-3)


def test_the_tie_break_moves_the_margin_within_its_bound():
    """One causal piece's LP with its handover tie-break against the bare margin LP: the tie-break only costs
    margin, and at most shift_bound."""
    from rl.oracle import shift_bound

    rng = np.random.default_rng(1)
    for _ in range(3):
        acc, kick = np.zeros((100, 3)), np.zeros((100, 3))
        acc[:, :2] = rng.uniform(-400, 400, 2)
        kick[30, :2] = rng.uniform(-500, 500, 2)
        bare = solve(acc, kick, [0, 0], [0, 0], AU, Ball())["m"]
        for b in (30, 60, 100):
            tied = solve(acc, kick, [0, 0], [0, 0], AU, Ball(), handover=b)["m"]
            assert -1e-6 <= bare - tied <= shift_bound(b, 140.0, bare, AU), (b, bare, tied)


def test_each_axis_has_its_own_authority():
    """Authority per axis (x: the pitch's cap, y: the roll's): a push the x tilt holds, the y tilt (a smaller cap)
    cannot; swapping the axes anywhere in the program flips both."""
    au = Authority(cap=(10.0, 2.0), W=(1e4, 1e4), Wdot=(1e7, 1e7), P=(0.0, 0.0), V=(0.0, 0.0), A=(0.0, 0.0))
    z = np.zeros((200, 3))
    push = 0.6 * G * np.sin(np.radians(10.0)) / 1.4
    ax, ay = z.copy(), z.copy()
    ax[:, 0], ay[:, 1] = push, push
    assert solve(ax, z, [0, 0], [0, 0], au, GRIP)["m"] > 0
    assert solve(ay, z, [0, 0], [0, 0], au, GRIP)["m"] < 0


def test_a_kick_in_the_air_is_the_whole_dv_and_a_hop_spans_the_pieces():
    """Horizontal Δv during a hop does not roll (no contact): the whole Δv. airborne(): 2·Δv_z/g from each upward kick."""
    from rl.oracle import airborne

    kz = np.zeros(100)
    kz[10] = 0.5 * G * 0.1  # in the air 0.1 s
    n = int(np.ceil(2 * kz[10] / G / DT))
    air = airborne(kz)
    assert np.flatnonzero(air).tolist() == list(range(10, 10 + n + 1))
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[0, 0], k[0, 2] = 300.0, 1000.0  # up and sideways at once
    on = solve(z, k, [0, 0], [0, 0], FAST, GRIP)
    k2 = k.copy()
    k2[0, 2] = 0.0  # the same sideways kick on the plate: rolls at Δv/(1 + k)
    assert on["v"][1, 0] > solve(z, k2, [0, 0], [0, 0], FAST, GRIP)["v"][1, 0] * 1.3
