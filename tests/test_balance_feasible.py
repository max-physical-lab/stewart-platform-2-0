"""control/feasible.py crank_limits: a tilt whose rate is within w_cap and whose rate changes within dw per guard step makes a crank the
guard reads within the budget, on uneven ticks, anywhere in the cone; 1.5 × dw does not (the bound is not vacuous)."""

import cmath
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.ctlkernel import tilt_pose
from control.feasible import RINGS, SPOKES, STENCIL, crank_limits
from control.pointplan import THROW_JERK
from core.angle import DEG
from core.units import G_MM
from host.safety.accel import A_PLAN, V_BALANCE, guard_readings
from hwc.serve.machine.modes import POSE_TTL_S
from hw.ball import BALLS
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant
from tests.estimates import ball_at


@pytest.fixture(scope="module")
def setup():
    p = Plant("golf")
    spec, cap, ball = ControlSpec(), p.tilt_cap, p.ball
    assert cap is not None and ball is not None
    tm, k, c = cap, ball.k, pivot(p)  # (the certified cone: the law's only tilt limit)
    b = Balancer(k, c, tm, spec)  # (its a_cap and, bound, w_cap)
    ik = CrankIK(p.rig)
    b.bound(ik, p.home, A_PLAN, V_BALANCE)
    return p, ik, k, c, tm, b, b.limits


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


def test_a_throw_of_the_ball_asks_for_less_than_the_plate_turns(setup):
    *_, b, _ = setup
    assert THROW_JERK < 0.7 * b.w_cap, "the rest is for the feedback on the ball that is thrown"


def test_the_limits_hold_the_crank_within_the_budget(setup):
    *_, L = setup
    worst = _worst(setup, 2 * L.omega * L.w_cap)  # (the whole cone's: the edge's rate and dw)
    assert worst <= L.budget
    assert worst > 0.6 * L.budget  # the walk reaches the bound's neighbourhood: a test that could fail
    assert 0 < L.margin < 0.1


def test_the_bound_law_spends_the_crank_whole_and_nothing_else_caps_it(setup):
    """The crank's speed, its acceleration and the certified cone are the law's only limits: at level the tilt turns a crank as fast as a balance may, what
    that leaves of the acceleration is spent to the last deg/s² on dw = 2·ω·r, and the cone is the plant's, not a cap of the law's own."""
    p, ik, _, _, tm, b, L = setup
    assert b.cone == tm == p.tilt_cap and tm > 20  # (golf: 23.6°; the law capped itself at 12° until 12-14)
    assert b.omega == L.omega and b.w_cap == L.w_cap == L.rate[-1]
    assert (
        np.all(np.diff(L.rate) <= 0) and L.rate[0] > 1.2 * L.rate[-1]
    )  # (the crank has more room near level: read where the plate is)
    assert L.v_peak == pytest.approx(V_BALANCE, rel=1e-9)  # the speed: used whole at level, passed nowhere
    assert 0.9 * L.budget < 2 * L.omega * V_BALANCE < L.budget  # level: the shaper has all the rate's own term leaves
    accel = L.H * L.w_cap**2 + L.J * 2 * L.omega * L.w_cap
    assert max(L.J * L.w_cap / V_BALANCE, accel / L.budget) == pytest.approx(
        1.0, rel=1e-9
    )  # the edge: one of the two is used whole
    assert L.dw == 2 * L.omega * L.rate[0]
    assert (
        b.rate_at(0.0, 0.0) == L.rate[1] and b.rate_at(b.a_cap, 0.0) == L.rate[-1]
    )  # (one ring out: never above the disk that holds it)
    mid = RINGS // 2
    assert b.rate_at(L.rho[mid], 0.0) == L.rate[mid + 1] < L.rate[mid]
    assert b.rate_at(L.rho[mid], 0.01) < b.rate_at(L.rho[mid], 0.0)  # (and a step's own way farther out)
    with pytest.raises(ValueError, match="takes more than"):  # (a speed whose own term leaves the shaper nothing)
        crank_limits(ik, p.home, b.c, b.k, tm, A_PLAN, 5 * V_BALANCE)


def test_the_engines_sweep_of_the_cone_goes_as_fast_as_the_law():
    """rtcore's tests/tube_region.rs sweeps the cone of a REAL rig at the law's greatest tilt rates (LAW_DEG_S: through level, round the cap) and reads what
    the board would: here the law bound to that rig's cranks gives those rates, so a law made faster is not judged by a sweep of the old speed."""
    core = Path(__file__).parents[1] / "rtcore"
    doc = json.loads((core / "testdata/balance_stream.json").read_text())
    found = re.search(
        r"LAW_DEG_S: \[f64; 2\] = \[([\d.]+), ([\d.]+)\]", (core / "crates/sp2-core/tests/tube_region.rs").read_text()
    )
    assert found is not None
    legs = []
    for g in doc["legs"]:
        low = np.array(g["pivot"]) + g["c"] * np.array(g["e1"])
        up = low + [g["rod"], 0, 0]  # (any point a rod away: the mount puts it where the leg's upper joint is)
        mount = {"R": np.eye(3), "t": np.array(g["upper"]) - up}
        legs.append({"joints": [{"point": g["pivot"], "dir": g["w"]}], "lower": low, "upper": up, "mount": mount})
    k = BALLS["golf"].k
    law = Balancer(k, doc["pivot"], doc["cap_deg"])
    law.bound(
        CrankIK({"platform": {"center": doc["center"]}, "legs": legs}), [*doc["home"], 0, 0, 0], A_PLAN, V_BALANCE
    )
    assert law.limits is not None
    rates = [math.degrees(law.limits.rate[j] * (1 + k) / G_MM) for j in (0, -1)]
    assert rates == pytest.approx([float(x) for x in found.groups()], abs=0.05)


def _delay_margin(k, omega: float, calm: float, lag: float) -> float:
    """The delay (s) the law's loop stands at its least crossover, less `lag`: its phase left over the crossover rate.
    The loop (control/balancer.py): stages x0 (corner `calm`), x1 and a (corner `omega`), gains `k`."""
    stage = np.array([1.0, omega])
    low = np.polyadd(np.polymul([1.0, calm * (1 + k[2])], np.polymul(stage, stage)), calm * omega * k[3] * stage)
    low[-1] += calm * omega * omega * k[4]
    top = calm * omega * omega * np.array([k[1], k[0]])

    def square(p):
        turned = p * 1j ** np.arange(len(p) - 1, -1, -1)
        return np.polymul(turned, turned.conj()).real

    def at(p, x: float) -> complex:
        return complex(np.dot(p, (1j * x) ** np.arange(len(p) - 1, -1, -1)))

    roots = np.roots(np.polysub(np.polymul(square(low), [1.0, 0, 0, 0, 0]), square(top)))
    crossings = [float(r.real) for r in roots if abs(r.imag) <= 1e-7 * abs(r) and r.real > 0]
    return min(cmath.phase(at(top, x) / at(low, x)) / x for x in crossings) - lag


@pytest.mark.parametrize("name", sorted(BALLS))
def test_every_balls_law_stands_commands_twice_as_old_as_a_live_stream_can_give_it(name: str):
    """In the certified cone the plate follows the newest command (rtcore machines/stewart/core/tube.rs `in_region`), and one not renewed for POSE_TTL_S
    has run out: with the law bound to the machine's own crank, a command twice that old must still be inside the loop's delay margin, or the
    balance swings on commands a live stream can give off the cone."""
    p = Plant(name)
    assert p.tilt_cap is not None
    law = Balancer(BALLS[name].k, pivot(p), p.tilt_cap, lag=0.015)  # (the drives' lag of the REAL laws of 2026-12-24)
    law.bound(CrankIK(p.rig), p.home, A_PLAN, V_BALANCE)
    assert law.K is not None
    assert _delay_margin(law.K, law.omega, law.spec.calm, law.lag) > 2 * POSE_TTL_S


def test_half_again_the_limit_breaks_the_budget(setup):
    *_, L = setup
    assert _worst(setup, 1.5 * 2 * L.omega * L.w_cap) > L.budget


def _law_worst(setup, spec: ControlSpec, shape: tuple[float, float] | None = None, lose: bool = False) -> float:
    """The guard's largest reading of the Balancer's own poses under estimates that jump every camera frame (8.3 ms: ±10 mm,
    ±150 mm/s, and now and then 120 mm out, which drives the tilt to its cap), on 1.2/1.3 ms ticks with skipped (2.5 ms),
    catch-up (0.25 ms) and stalled (30–120 ms) ones; `lose`: now and then no estimate for 20–300 ms. `shape`: the law's own (ω rad/s, r mm/s³)
    instead of the crank's (bound)."""
    p, ik, k, c, tm, _, _ = setup
    rng, worst = np.random.default_rng(1), 0.0
    for _ in range(4):
        law = Balancer(k, c, tm, spec)
        if shape is None:
            law.bound(ik, p.home, A_PLAN, V_BALANCE)
        else:
            law.shape(*shape)
        t, frame, est, ts, qs, gone = 0.0, 0.0, None, [], [], 0.0
        for _n in range(2400):
            t += float(
                rng.choice([0.0012, 0.0013, 0.0025, 0.00025, 0.03, 0.12], p=[0.445, 0.445, 0.05, 0.05, 0.007, 0.003])
            )
            if est is None or t >= frame:
                frame = t + 1 / 120
                far = rng.random() < 0.05
                pos = rng.normal(0, 10, 2) + (rng.normal(size=2) / 0.01 * 1.2 if far else 0)
                if lose and t >= gone and rng.random() < 0.03:
                    gone = t + rng.uniform(0.02, 0.3)
                est = {**ball_at(pos, rng.normal(0, 150, 2)), "ok": t >= gone}
            ts.append(t)
            qs.append(ik.reach(p.home + law(t, est))[0])
        worst = max(worst, float(guard_readings(np.array(ts), np.array(qs))[1].max()))
    return worst


@pytest.mark.parametrize("lose", [False, True])
def test_the_bound_law_reads_within_the_budget_on_uneven_ticks_and_through_losses(setup, lose):
    *_, L = setup
    assert _law_worst(setup, ControlSpec(), lose=lose) <= L.budget


def test_a_shaper_too_fast_for_the_crank_breaks_the_budget(setup):
    """The test above can fail: shaped by hand (ω 250 rad/s, r of 60°/s) instead of by the crank, the law breaks the budget."""
    p, *_, L = setup
    assert p.ball is not None
    rate = G_MM / (1 + p.ball.k) * 60.0 * DEG
    assert _law_worst(setup, ControlSpec(), shape=(250.0, rate)) > 2 * L.budget


def test_the_grid_is_one_compiled_pass_the_links_reader_does_not_wait_behind(setup):
    """#945: this runs at each Balance install in the hub. As a loop of ~5,600 IK calls it held the interpreter until the reader starved and
    the G474 heard nothing; `reach_many` lets the interpreter go."""
    p, ik, k, c, tm, _, L = setup
    asked: list[int] = []

    class OnePass:  # (no `reach`: a loop over poses fails here)
        def reach_many(self, poses):
            asked.append(len(poses))
            return ik.reach_many(poses)

    again = crank_limits(OnePass(), p.home, c, k, tm, A_PLAN, V_BALANCE)
    assert again.omega == L.omega and np.array_equal(again.rate, L.rate)
    assert asked == [(RINGS + 1) * SPOKES * len(STENCIL)]
