"""control/feasible.py crank_limits: a tilt whose rate is within w_cap and whose rate changes within dw per guard step makes a crank the
guard reads within the budget, on uneven ticks, anywhere in the cone; 1.5 × dw does not (the bound is not vacuous)."""

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.ctlkernel import tilt_pose
from control.feasible import RINGS, SPOKES, STENCIL, crank_limits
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
    b = Balancer(k, c, spec)  # (its a_cap and w_cap)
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


def _law_worst(setup, spec: ControlSpec, bound: bool, lose: bool = False) -> float:
    """The guard's largest reading of the Balancer's own poses under estimates that jump every camera frame (8.3 ms: ±10 mm,
    ±150 mm/s, and now and then 120 mm out, which drives the tilt to its cap), on 1.2/1.3 ms ticks with skipped (2.5 ms),
    catch-up (0.25 ms) and stalled (30–120 ms) ones; `lose`: now and then no estimate for 20–300 ms."""
    p, ik, k, c, _, _, _ = setup
    rng, worst = np.random.default_rng(1), 0.0
    for _ in range(4):
        law = Balancer(k, c, spec)
        if bound:
            law.bound(ik, p.home, A_PLAN, 937.5)
        t, frame, est, ts, qs, gone = 0.0, 0.0, None, [], [], 0.0
        for _n in range(2400):
            t += float(rng.choice([0.0012, 0.0013, 0.0025, 0.00025, 0.03, 0.12], p=[0.445, 0.445, 0.05, 0.05, 0.007, 0.003]))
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


@pytest.mark.parametrize("lose", [False, True])
def test_the_bound_law_reads_within_the_budget_on_uneven_ticks_and_through_losses(setup, lose):
    *_, tm, _, L = setup
    assert _law_worst(setup, ControlSpec(tilt_max=tm), bound=True, lose=lose) <= L.budget


def test_a_shaper_too_fast_for_the_crank_is_slowed_by_the_bound(setup):
    """The test above can fail: a shaper ten times faster breaks the budget unbound, and `bound` lowers it until it does not."""
    *_, tm, _, L = setup
    fast = ControlSpec(tilt_max=tm, omega=250.0, slew=60.0)
    assert _law_worst(setup, fast, bound=False) > 2 * L.budget
    assert _law_worst(setup, fast, bound=True) <= L.budget


def test_the_grid_is_one_compiled_pass_the_links_reader_does_not_wait_behind(setup):
    """#945: this runs at each Balance install in the hub. As a loop of ~5,600 IK calls it held the interpreter until the reader starved and
    the G474 heard nothing; `reach_many` lets the interpreter go."""
    p, ik, k, c, tm, b, L = setup
    asked: list[int] = []

    class OnePass:  # (no `reach`: a loop over poses fails here)
        def reach_many(self, poses):
            asked.append(len(poses))
            return ik.reach_many(poses)

    assert crank_limits(OnePass(), p.home, c, k, tm, b.w_cap, A_PLAN, 937.5) == L
    assert asked == [(RINGS + 1) * SPOKES * len(STENCIL)]
