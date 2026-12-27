"""host/cal/zerogate.py planned_rate_deg_s: the move-home cap's rate is the crank speed along the plan, through the platform's IK, and an upper bound
on it (#1442: the pose speed in mm/s and deg/s was read as crank rad/s; #1361: a peak between samples escaped). Each case plans the way home as
production does (host/session/homeplan.py home_plan), and moves into the steep band at the reach edge, and measures the crank peak on a grid 10 times
finer through the same IK."""

import numpy as np
import pytest

from core.rig import rig_of
from host.base.rigdata import PARK_POSE
from host.cal import zerogate
from host.cal.calibrate import HOME
from host.rules.dynamics import model_for
from host.rules.plan import Path, budget, plan_path
from host.rules.planning import Plan, plan_move
from host.served.realtwin import twin_of
from host.session.homeplan import home_plan

RATE = 800.0
FINE = 10 * zerogate.RATE_SAMPLES
EDGE_SCALE = np.array([60, 60, 40, 20, 20, 20.0])  # mm, deg: a random direction's scale for `edge_moves`
MOVES = ([0, 0, 4, 0, 0, 0], [0, 0, 30, 0, 0, 0], [15, -10, 10, 0, 0, 0], [0, 0, 10, 8, 0, 0], [0, 0, 10, 0, -6, 5])


@pytest.fixture(scope="module")
def twin():
    from kin.crank import CrankIK

    _, safety = twin_of("golf")
    rig = rig_of()
    yield safety, rig, CrankIK(rig)
    safety.close()


def measured_peak_deg_s(ik, plan) -> float:
    """The largest crank speed of any leg along the plan, deg/s: central differences on FINE steps of each move's time."""
    peak = 0.0
    for move in getattr(plan, "plans", [plan]):
        dt = float(move.T) / FINE
        prev, q = None, []
        for k in range(FINE + 1):
            qk, ok = ik.reach(np.asarray(move(k * dt), float), prev=prev)
            assert ok.all()
            q.append(qk)
            prev = qk
        v = np.degrees(np.array(q[2:]) - np.array(q[:-2])) / (2 * dt)
        peak = max(peak, float(np.abs(v).max()))
    return peak


@pytest.mark.parametrize("d", MOVES)
def test_the_rate_bounds_the_crank_peak_of_a_platform_way_home_and_is_tight(twin, d):
    safety, rig, ik = twin
    home = np.asarray(HOME, float)
    plan = home_plan(safety, rig, RATE, home + d, home)
    got, peak = zerogate.planned_rate_deg_s(plan, rig), measured_peak_deg_s(ik, plan)
    assert got is not None
    assert got >= peak, (got, peak)  # an upper bound: the cap is never checked against less than the cranks do
    assert got <= 1.02 * peak, (
        got,
        peak,
    )  # the crank speed, not the pose speed read as rad/s (#1442: 180/pi and the IK's gain)


@pytest.mark.parametrize("reverse", [False, True])
def test_a_path_of_moves_is_bounded_on_its_fastest_move(twin, reverse):
    """Both orders: the fastest move first, then last, so a bound that reads one move only is caught either way."""
    _, rig, ik = twin
    home = np.asarray(HOME, float)
    points = [home + [0, 0, 20, 0, 0, 0], home + [10, 0, 5, 0, 4, 0], home]
    plan = plan_path(model_for(rig), RATE, points[::-1] if reverse else points, 1.0)
    assert isinstance(plan, Path) and len(plan.plans) == 2
    got, peak = zerogate.planned_rate_deg_s(plan, rig), measured_peak_deg_s(ik, plan)
    assert got is not None and peak <= got <= 1.02 * peak, (got, peak)
    floored = plan_path(
        model_for(rig), RATE, points, 1.0, floors=[2.0, 3.0]
    )  # (each leg its own least time, the later ones too)
    assert isinstance(floored, Path) and [leg.T for leg in floored.plans] == [2.0, 3.0]


def test_a_plan_out_of_the_cranks_reach_has_no_rate_and_the_cap_refuses_it(twin):
    _, rig, _ = twin
    home = np.asarray(HOME, float)
    plan = Plan(home, home + [0, 0, 500, 0, 0, 0], 1.0, 1.0, None)
    assert zerogate.planned_rate_deg_s(plan, rig) is None
    assert "unknown" in (zerogate.home_refusal(None, 100.0) or "")


def edge_moves(ik, n: int, seed: int = 1442) -> list:
    """`n` moves from home to 97 to 99.9 % of the way to the cranks' reach edge along random directions (mm and deg scaled by EDGE_SCALE): the steep
    band, where the IK's gain grows and the bound's assumption (q'' varies little within two steps) is weakest. A direction whose path the planner
    refuses (it leaves the workspace) is skipped."""
    rng, home, out = np.random.default_rng(seed), np.asarray(HOME, float), []
    dyn = model_for(rig_of())
    while len(out) < n:
        d = rng.normal(size=6)
        u = d / np.linalg.norm(d) * EDGE_SCALE
        if ik.reach(home + 4.0 * u)[1].all():
            continue
        lo, hi = 0.0, 4.0
        for _ in range(50):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if ik.reach(home + mid * u)[1].all() else (lo, mid)
        try:
            out.append(plan_path(dyn, RATE, [home, home + rng.uniform(0.97, 0.999) * lo * u], 1.0))
        except ValueError:
            continue
    return out


def test_the_rate_bounds_the_crank_peak_in_the_steep_band_at_the_reach_edge(twin):
    """Measured (34559: 100 such edge moves and 60 certified ways home, other draws of the same kind, ground truth 10x denser): bound/peak min
    1.00154, p1 1.00154, none below 1; with the margin taken away every one is below 1 (0.999999): the margin is what makes it a bound."""
    _, rig, ik = twin
    for plan in edge_moves(ik, 8):
        got, peak = zerogate.planned_rate_deg_s(plan, rig), measured_peak_deg_s(ik, plan)
        assert got is not None and peak <= got <= 1.02 * peak, (got, peak, plan.end.tolist())


@pytest.mark.parametrize(
    "T, end_offset",
    [
        (float("nan"), 4.0),  # no time: an unknown rate
        (float("inf"), 4.0),
        (-1.0, 4.0),
        (0.0, 4.0),  # 0 s to go 4 mm: a jump (Plan.__call__ returns the end at once)
    ],
    ids=["nan", "inf", "negative", "zero_time_jump"],
)
def test_a_move_with_no_finite_time_to_run_on_has_no_rate(twin, T, end_offset):
    """Malformed plan times fail closed (#1442 R1): an unknown rate is None, which the cap refuses, never 0.0, which every cap passes."""
    _, rig, _ = twin
    home = np.asarray(HOME, float)
    assert zerogate.planned_rate_deg_s(Plan(home, home + [0, 0, end_offset, 0, 0, 0], T, 0.0, None), rig) is None


def test_the_planners_null_move_is_no_motion(twin):
    """The planner plans a move shorter than NULL_MOVE at T = 0 (planning.py plan_move): no motion, rate 0, alone or in a Path."""
    _, rig, _ = twin
    home = np.asarray(HOME, float)
    null = Plan(home, home + [0, 0, 1e-10, 0, 0, 0], 0.0, 0.0, None)
    assert zerogate.planned_rate_deg_s(null, rig) == 0.0
    dyn = model_for(rig)
    move = plan_move(dyn, budget(dyn, RATE), home, home + [0, 0, 4, 0, 0, 0])
    short = plan_move(dyn, budget(dyn, RATE), home, home + [0, 0, 4, 0, 0, 0], 1.0, move.T / 2)
    assert short.T == move.T > 0  # a least time under what the motors need never hurries them
    alone = zerogate.planned_rate_deg_s(move, rig)
    assert alone is not None and alone > 0
    assert zerogate.planned_rate_deg_s(Path([null, move]), rig) == alone


@pytest.mark.parametrize(
    "T, why",
    [
        (1e-300, "the slope overflows to inf"),
        (1e-310, "the step is subnormal: 0/0 slopes, a NaN bound that max() would drop for the earlier 0.0"),
        (1e-321, "the step underflows to 0"),
    ],
    ids=["inf_bound", "nan_bound", "zero_step"],
)
def test_a_time_too_short_for_a_finite_bound_has_no_rate(twin, T, why):
    """A positive T whose bound is not a finite number (#1442 R1): None, never the 0.0 a dropped NaN leaves, nor a ZeroDivisionError."""
    _, rig, _ = twin
    home = np.asarray(HOME, float)
    assert zerogate.planned_rate_deg_s(Plan(home, home + [0, 0, 4, 0, 0, 0], T, 0.0, None), rig) is None, why


# The fixed way's plate limits (mm/s, deg/s, mm/s², deg/s²): a way home or to park is timed for the
# plate, long or short (host/session/homeplan.py, host/base/rigdata.py). Min-jerk peaks are
# 1.875·d/T and 5.7735·d/T² per leg, translation and tilt each the norm of their three axes.
WAY_V, WAY_A = (40.0, 8.0), (40.0, 16.0)


def _plate_peaks(plan) -> list[tuple[float, float, float, float]]:
    out = []
    for m in getattr(plan, "plans", [plan]):
        if m.T <= 0:
            continue
        d = np.asarray(m.end, float) - np.asarray(m.start, float)
        dt, dr = float(np.linalg.norm(d[:3])), float(np.linalg.norm(d[3:]))
        out.append((1.875 * dt / m.T, 1.875 * dr / m.T, 5.7735 * dt / m.T**2, 5.7735 * dr / m.T**2))
    return out


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(lambda home: np.asarray(PARK_POSE, float), id="park_to_home"),
        pytest.param(lambda home: home + [0, 0, 20, 0, 0, 0], id="20mm_down"),
        pytest.param(lambda home: home + [0, 0, 0, 10, 0, 0], id="10deg_back"),
        pytest.param(lambda home: home + [0.2, 0, 0, 0, 0, 0], id="a_hair"),
        pytest.param(lambda home: home + [15, -10, 10, 8, -6, 5], id="mixed"),
        pytest.param(lambda home: np.zeros(6), id="pose0_way_out"),
    ],
)
def test_no_fixed_way_exceeds_the_plate_limits(twin, start):
    """Every leg of a fixed way (no speed asked: host/session/homeplan.py) within the four numbers,
    and never under the motors' own shortest time (Tmin)."""
    safety, rig, _ = twin
    home = np.asarray(HOME, float)
    plan = home_plan(safety, rig, RATE, start(home), home)
    assert plan.T >= plan.Tmin
    for v_mm, v_deg, a_mm, a_deg in _plate_peaks(plan):
        assert v_mm <= WAY_V[0] * (1 + 1e-6), (v_mm, v_deg, a_mm, a_deg)
        assert v_deg <= WAY_V[1] * (1 + 1e-6), (v_mm, v_deg, a_mm, a_deg)
        assert a_mm <= WAY_A[0] * (1 + 1e-6), (v_mm, v_deg, a_mm, a_deg)
        assert a_deg <= WAY_A[1] * (1 + 1e-6), (v_mm, v_deg, a_mm, a_deg)
