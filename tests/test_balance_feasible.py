"""control/feasible.py crank_limits: a tilt whose rate is within w_cap and whose rate changes within dw per guard step makes a crank the
guard reads within the budget, on uneven ticks, anywhere in the cone; 1.5 × dw does not (the bound is not vacuous)."""

import math

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.ctlkernel import tilt_pose
from control.feasible import crank_limits
from core.units import G_MM
from host.safety.accel import A_PLAN, guard_readings
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant


@pytest.fixture(scope="module")
def setup():
    p = Plant("golf")
    spec, cap, ball = ControlSpec(), p.tilt_cap, p.ball
    assert cap is not None and ball is not None
    tm, k, c = min(spec.tilt_max, cap), ball.k, pivot(p)
    b = Balancer(k, c, spec)
    ik = CrankIK(p.rig)
    return p, ik, k, c, tm, b, crank_limits(ik, p.home, c, k, tm, b.w_cap, A_PLAN, 937.5)


def _worst(setup, dw: float, trials: int = 12) -> float:
    """The guard's largest reading over random walks of a: w chases a full-rate direction (inward past 0.7 a_cap), its change held to
    dw over the guard's Δt ((dt + dt_prev)/2) on 1.2/1.3/2.5 ms ticks (a skipped tick), in the kernel's order (target within w_cap first)."""
    p, ik, k, c, tm, b, _ = setup
    rng, worst, pose = np.random.default_rng(0), 0.0, np.empty(6)
    for _ in range(trials):
        a, w, t, dtp = rng.uniform(-0.5, 0.5, 2) * b.a_cap, np.zeros(2), 0.0, 1 / 800
        ts, qs, tgt = [], [], rng.normal(size=2)
        for n in range(1200):
            dt = float(rng.choice([0.0012, 0.0013, 0.0025]))
            tgt = rng.normal(size=2) if n % 40 == 0 else tgt
            d = -a if np.hypot(*a) > 0.7 * b.a_cap else tgt
            want = d / np.hypot(*d) * b.w_cap - w
            lim = dw * (dt + dtp) / 2
            w = w + (want if np.hypot(*want) <= lim else want * lim / np.hypot(*want))
            a, t, dtp = a + w * dt, t + dt, dt
            assert np.hypot(*a) < b.a_cap
            tilt_pose(a[0], a[1], k, tm, c, pose)
            ts.append(t)
            qs.append(ik.reach(p.home + pose)[0])
        worst = max(worst, float(guard_readings(np.array(ts), np.array(qs))[1].max()))
    return worst


def test_the_limits_hold_the_crank_within_the_budget(setup):
    *_, L = setup
    worst = _worst(setup, L.dw)
    assert worst <= L.budget
    assert worst > 0.6 * L.budget  # the walk reaches the bound's neighbourhood: a test that could fail
    assert L.v_peak < 937.5 and 0 < L.margin < 0.1


def test_half_again_the_limit_breaks_the_budget(setup):
    *_, L = setup
    assert _worst(setup, 1.5 * L.dw) > L.budget


def test_the_crank_bound_is_far_under_the_balls_own(setup):
    """The crank's tilt acceleration (about 4,200 deg/s²) is several times under the ball-hop limit at the center (lift·g/s_min, 28,100):
    the per-frame spikes of #424."""
    *_, k, _, _, b, L = setup
    tilt_dd = math.degrees(L.dw * (1 + k) / G_MM)  # deg/s²: the tilt's acceleration the crank allows
    lift = math.degrees(b.spec.lift * G_MM / b.spec.s_min)
    assert 3000 < tilt_dd < 5000 and lift > 5 * tilt_dd


def _law_worst(setup, bound: bool, lose: bool = False) -> float:
    """The guard's largest reading of the Balancer's own poses (control/ctlkernel.py step) under estimates that jump every camera
    frame (8.3 ms: ±10 mm, ±150 mm/s, and now and then 120 mm out, which drives the tilt to its cap), on 1.2/1.3 ms ticks with skipped
    (2.5 ms) and catch-up (0.25 ms) ones; `lose`: now and then no estimate for 20–300 ms (Balancer._level, then the law again: #427)."""
    p, ik, k, c, tm, _, _ = setup
    rng, worst = np.random.default_rng(1), 0.0
    for _ in range(4):
        law = Balancer(k, c, ControlSpec(tilt_max=tm))
        if bound:
            law.bound(ik, p.home, A_PLAN, 937.5)
        t, frame, est, ts, qs, gone = 0.0, 0.0, None, [], [], 0.0
        for _n in range(2400):
            t += float(rng.choice([0.0012, 0.0013, 0.0025, 0.00025], p=[0.45, 0.45, 0.05, 0.05]))
            if est is None or t >= frame:
                frame = t + 1 / 120
                far = rng.random() < 0.05
                pos = rng.normal(0, 10, 2) + (rng.normal(size=2) / 0.01 * 1.2 if far else 0)
                if lose and t >= gone and rng.random() < 0.03:
                    gone = t + rng.uniform(0.02, 0.3)
                est = {"ok": t >= gone, "pos": pos, "vel": rng.normal(0, 150, 2), "bias": np.zeros(2)}
            ts.append(t)
            qs.append(ik.reach(p.home + law(t, est))[0])
        worst = max(worst, float(guard_readings(np.array(ts), np.array(qs))[1].max()))
    return worst


def test_the_bound_law_reads_within_the_budget_on_uneven_ticks(setup):
    *_, L = setup
    assert _law_worst(setup, bound=True) <= L.budget


def test_the_bound_law_reads_within_the_budget_through_losses(setup):
    *_, L = setup
    assert _law_worst(setup, bound=True, lose=True) <= L.budget


def test_the_unbound_law_does_not(setup):
    *_, L = setup
    assert _law_worst(setup, bound=False) > 3 * L.budget


def test_the_laws_first_step_holds_the_budget_after_a_shorter_tick(setup):
    """The law's first call after a reset knows no tick before it: that Δt is taken as 0, not as the next step's own (REAL, 2026-12-12:
    a step 8.3 ms after a 1.3 ms tick changed the tilt's rate 1.7× past the crank's bound and the guard tripped)."""
    p, ik, k, c, tm, _, L = setup
    law = Balancer(k, c, ControlSpec(tilt_max=tm))
    law.bound(ik, p.home, A_PLAN, 937.5)
    est = {"ok": True, "pos": np.array([10.0, 0.0]), "vel": np.array([300.0, 0.0]), "bias": np.zeros(2)}
    ts = np.array([0.0, 0.00125, 0.0025, 0.0108])  # a move ends at rest; the law's first call; a long tick after it
    poses = [np.zeros(6), np.zeros(6), law(ts[2], est), law(ts[3], est)]
    a = guard_readings(ts, np.array([ik.reach(p.home + x)[0] for x in poses]))[1]
    assert 0.3 * L.budget < a.max() <= L.budget
