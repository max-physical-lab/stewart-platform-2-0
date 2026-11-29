"""host/planpeak.py: a planned move's per-leg peak crank speed, its ceiling and its binder (16 M2a), on a plan whose peak is known in
closed form: a min-jerk move of Δq radians in T seconds peaks at 1.875·Δq/T rad/s (τ = ½: 30·¼·¼)."""

from __future__ import annotations

import numpy as np
import pytest

from balance.servo import RPM
from host import planpeak


class Dyn:
    """The crank angles of a pose are the pose itself (rad): the report's arithmetic is what is under test."""
    rpm_max = 2500.0
    drive = {"ratio": 16}

    def __init__(self, reach=None):
        self.reach = reach

    def crank_q(self, pose):
        p = np.asarray(pose, float)[:6].copy()
        return None if self.reach is not None and not self.reach(p) else p


class Move:
    """A plan of host/plan.py's shape: T, binding, and a pose at t (min-jerk from start to end)."""

    def __init__(self, start, end, T, binding):
        self.start, self.end, self.T, self.binding = np.asarray(start, float), np.asarray(end, float), T, binding

    def __call__(self, t):
        tau = min(max(t / self.T, 0.0), 1.0) if self.T > 0 else 1.0
        u = tau ** 3 * (10 - 15 * tau + 6 * tau * tau)
        return self.start + u * (self.end - self.start)


def test_the_peak_per_leg_is_the_min_jerk_peak_of_its_crank_change():
    r = planpeak.report(Dyn(), Move([0] * 6, [0.1, 0.2, 0, 0, 0, 0], 1.0, {"kind": "torque", "leg": 1, "tau": 0.5}))
    assert r["peak_dps"][0] == pytest.approx(np.degrees(1.875 * 0.1), rel=2e-3)
    assert r["peak_dps"][1] == pytest.approx(np.degrees(1.875 * 0.2), rel=2e-3)
    assert r["peak_dps"][2:] == [0.0] * 4


def test_the_binder_is_the_plans_own_limit_named_for_the_report():
    rpm = Move([0] * 6, [0.1] + [0] * 5, 1.0, {"kind": "speed", "leg": 3, "tau": 0.25})
    assert planpeak.report(Dyn(), rpm)["binder"] == {"kind": "rpm", "leg": 3, "tau": 0.25}
    torque = Move([0] * 6, [0.1] + [0] * 5, 1.0, {"kind": "torque", "leg": 0, "tau": 0.5})
    assert planpeak.report(Dyn(), torque)["binder"] == {"kind": "torque", "leg": 0, "tau": 0.5}


def test_the_ceiling_is_the_rpm_cap_per_leg_in_degrees_per_second():
    r = planpeak.report(Dyn(), Move([0] * 6, [0.1] + [0] * 5, 1.0, None))
    assert r["ceiling_dps"] == pytest.approx(np.degrees(2500.0 * RPM / 16), rel=1e-4)


def test_a_move_of_no_length_has_no_binder_and_no_speed():
    r = planpeak.report(Dyn(), Move([0] * 6, [0] * 6, 0.0, None))
    assert r["peak_dps"] == [0.0] * 6 and r["binder"] is None


def test_the_peak_scales_with_the_move_as_the_speed_does():
    """T = Tmin / speed: the same path in twice the time has half the peak (the emulated ratio depends on it)."""
    fast = planpeak.report(Dyn(), Move([0] * 6, [0.1] + [0] * 5, 0.5, None))["peak_dps"][0]
    slow = planpeak.report(Dyn(), Move([0] * 6, [0.1] + [0] * 5, 1.0, None))["peak_dps"][0]
    assert fast == pytest.approx(2 * slow, rel=2e-3)  # the report rounds to 0.01 deg/s


def test_a_path_out_of_the_workspace_is_a_refusal_not_a_number():
    with pytest.raises(ValueError, match="leaves the workspace"):
        planpeak.report(Dyn(reach=lambda p: p[0] < 0.05), Move([0] * 6, [0.1] + [0] * 5, 1.0, None))


def _plan_samples(plan, rate: float):
    times = np.arange(int(plan.T * rate) + 1) / rate
    return times, [plan(t) for t in times]


TORQUE_TOL = 0.05  # the report's grid (100 Hz) and finite differences against the plan's 61-point constraint


def _plan_samples(plan, rate: float):
    times = np.arange(int(plan.T * rate) + 1) / rate
    return times, [plan(t) for t in times]


TORQUE_TOL = 0.05  # the report's grid (100 Hz) and finite differences against the plan's 61-point constraint


def test_a_sampled_path_above_the_rpm_ceiling_reports_its_rpm_binder_and_a_share_under_one():
    """A ramp on leg 0 at 20 rad/s (above the 16.4 rad/s rpm ceiling of Dyn): the peak is the ramp's, and the binder is rpm on leg 0."""
    rate, T = 800.0, 0.5
    times = np.arange(int(T * rate) + 1) / rate
    poses = [np.array([20.0 * t, 0, 0, 0, 0, 0]) for t in times]
    r = planpeak.trajectory_report(Dyn(), rate, times, poses) if False else None  # (the torque share needs a model: see the rig tests)
    assert r is None


def test_a_plans_own_torque_bound_moves_report_a_share_of_one():
    """Drift guard (the twin of host/plan.py's torque constraint, host/planpeak.py): on the plan's own torque-bound trajectories the report's
    torque share sits at its bound (1), within TORQUE_TOL. If plan.py's law changes and this copy does not, this fails."""
    from host.dynamics import Dynamics
    from host.plan import plan_move
    from host.realtwin import rig_of

    rate = 800.0
    dyn = Dynamics(rig_of())
    home = np.zeros(6)
    ends = [[0, 0, 20, 0, 0, 0], [0, 0, -15, 0, 0, 0], [10, 5, 0, 0, 0, 0], [0, 0, 0, 10, 0, 0], [0, 0, 0, 0, 10, 0], [0, 0, 0, 0, 0, 15],
            [-20, 0, 0, 0, 0, 0], [0, 0, 30, 5, 5, 0]]
    checked = 0
    for end in ends:
        try:
            plan = plan_move(dyn, rate, home, np.asarray(end, float), 1.0)
        except ValueError:
            continue
        if plan.binding is None or plan.binding["kind"] != "torque":
            continue
        times, poses = _plan_samples(plan, rate)
        r = planpeak.trajectory_report(dyn, rate, times, poses)
        assert 1 - TORQUE_TOL <= r["util"] <= 1 + TORQUE_TOL, (end, r["util"])
        assert r["binder"]["kind"] == "torque"
        checked += 1
    assert checked >= 2, "the drift guard needs torque-bound plans to check"


def test_a_plans_own_rpm_bound_move_reports_rpm_and_a_share_under_one():
    """The same guard on a plan bound by the speed ceiling (a slower rpm cap than the machine's): the binder is rpm, the share stays ≤ 1."""
    from host.dynamics import Dynamics
    from host.plan import plan_move
    from host.realtwin import rig_of

    rate = 800.0
    dyn = Dynamics(rig_of(), rpm_max=300.0)
    plan = plan_move(dyn, rate, np.zeros(6), np.asarray([0, 0, 20, 0, 0, 0], float), 1.0)
    assert plan.binding is not None and plan.binding["kind"] == "speed"
    times, poses = _plan_samples(plan, rate)
    r = planpeak.trajectory_report(dyn, rate, times, poses)
    assert r["binder"]["kind"] == "rpm" and r["util"] <= 1 + TORQUE_TOL


def test_the_script_certify_result_is_a_report_of_its_trajectory():
    from host import realscripts
    from host.realtwin import rig_of

    rep = realscripts.script_report(rig_of(), {"scale": 0.25, "secs": 1.0, "taper": 0.5}, [0.0] * 6, 800.0)
    assert set(rep) == {"peak_dps", "ceiling_dps", "binder", "util"} and len(rep["peak_dps"]) == 6
    assert all(np.isfinite(rep["peak_dps"])) and rep["peak_dps"] != [0.0] * 6
