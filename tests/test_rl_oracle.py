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


def test_a_kick_moves_the_ball_as_in_the_env():
    """The oracle's kick physics against rl/env.py's MuJoCo ball (golf, plate held, DR off), kick (300, 0, kz) mm/s:
    the soft contact takes up to ~50 mm/s up (no hop; rolling at Δv/(1 + k) at once), a hop keeps the whole Δv and
    the bounces turn it to rolling. Horizontal speed (mm/s) after the kick, oracle vs env."""
    import json
    from pathlib import Path

    from rl.disturb import Levels
    from rl.dr import DRSpec
    from rl.env import PoseEnv

    kzs = [0.0, 1e-3, 1.0, 50.0, 200.0, 500.0]
    lv = Levels.empty(len(kzs))
    lv.imp_t[:, 0] = 1.0
    lv.imp_dv[:, 0] = [(300.0, 0.0, kz) for kz in kzs]
    lv.x0[:] = (-120.0, 0.0)

    class Each:
        def sample(self, k, rng=None):
            return lv.take(np.arange(k) % len(kzs)), np.arange(k) % len(kzs)

        def report(self, *a):
            pass

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    e = PoseEnv(num_envs=len(kzs), law=law, dr=DRSpec(on=False), seed=0, teacher=Each(), enc=False)
    e.reset(seed=0)
    da, qa = 1 + e.models[0].nq + 6, 1 + 6
    v, z = [], []
    for _ in range(150):  # 1.5 s at 100 Hz
        e.step(np.zeros((len(kzs), 6)))
        v.append(e.S[:, da] * 1e3)
        z.append(e.S[:, qa + 2] * 1e3)
    v, z = np.array(v), np.array(z)
    held = Authority.iso(cap=1e-6, W=1e4, Wdot=1e7, P=0.0, V=0.0, A=0.0)
    for i, kz in enumerate(kzs):
        kick = np.zeros((80, 3))
        kick[50] = (300.0, 0.0, kz)
        r = solve(np.zeros((80, 3)), kick, [-120.0, 0.0], [0.0, 0.0], held, Ball())
        hopped = (z[100:140, i] - z[95, i]).max() > 1.0
        assert hopped == bool(r["hop"].any()), (kz, hopped)
        for dt_s in (0.12, 0.21, 0.42):  # env row 99 + 100·dt is t = 1 + dt; oracle state 50 + dt/DT is t = 1 + dt
            assert abs(r["v"][50 + round(dt_s / DT), 0] - v[99 + round(dt_s * 100), i]) < 35.0, (kz, dt_s)
        assert abs(r["v"][-1, 0] - v[-1, i]) < 0.03 * 214.3, kz


def test_a_hop_outlasts_its_piece():
    """flights() of the kicks before a causal cut: the bounce train and its conversion run on past the cut (rl/oracle.py
    causal hands them to the next piece as air and land)."""
    from rl.oracle import flights

    kick = np.zeros((60, 3))
    kick[10] = (300.0, 0.0, 500.0)  # τ0 0.10 s, bounces to ~0.5 s: 25 steps
    hop, conv = flights(kick, Ball())
    assert hop[10:35].all() and not hop[35:].any() and not hop[:10].any()
    assert conv[15:, 0].sum() < 0 and np.isclose(conv[:, 0].sum(), -300.0 * 0.4 / 1.4, rtol=1e-6)


def test_a_timed_out_lp_is_solved_by_the_fallback_to_the_same_label(monkeypatch):
    """TIME_LIMIT 0: every LP times out and FALLBACK (interior point) solves it: the labels are the simplex's within
    1e-3 mm (the tie-break makes the plan unique)."""
    from rl import oracle
    from rl.bank import label_levels

    lv = _eventful()
    want = label_levels(lv, AU, Ball(), 2.0)
    monkeypatch.setattr(oracle, "TIME_LIMIT", 0.0)
    calls, real = [], oracle.linprog
    monkeypatch.setattr(oracle, "linprog", lambda *a, **k: calls.append(k["method"]) or real(*a, **k))
    got = label_levels(lv, AU, Ball(), 2.0)
    assert oracle.FALLBACK in calls
    np.testing.assert_allclose(got, want, atol=1e-3)


def test_the_level_that_hung_the_10k_bank_labels(monkeypatch):
    """Regression (2026-10-22): the 10k box-A bank's level 9388 kept HiGHS's dual simplex cycling for hours; under the
    time limit its LPs fall back to interior point and the level labels."""
    from pathlib import Path

    from rl import oracle
    from rl.bank import DURATION, label_levels
    from rl.disturb import Levels

    z = np.load(Path(__file__).parent / "fixtures" / "oracle_hang.npz")
    lv = Levels(**{k: z[f"lv_{k}"] for k in Levels.__dataclass_fields__})
    cap, W, Wdot, P, V, A = (tuple(z[f"au_{k}"].tolist()) for k in ("cap", "W", "Wdot", "P", "V", "A"))
    au = Authority(cap, W, Wdot, P, V, A)  # a box's (disk False)
    ball = Ball(**{k: float(z[f"ball_{k}"]) for k in ("k", "mu", "R")})
    monkeypatch.setattr(oracle, "TIME_LIMIT", 5.0)
    assert np.isfinite(label_levels(lv, au, ball, DURATION)).all()
