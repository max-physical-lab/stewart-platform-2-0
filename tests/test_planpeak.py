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


def test_a_sampled_path_at_the_rpm_ceiling_is_bound_by_rpm_on_its_leg():
    """A ramp on leg 0 at 20 rad/s (above the 16.4 rad/s rpm ceiling of Dyn): the peak is the ramp's, and the binder is rpm on leg 0."""
    rate, T = 800.0, 0.5
    times = np.arange(int(T * rate) + 1) / rate
    poses = [np.array([20.0 * t, 0, 0, 0, 0, 0]) for t in times]
    r = planpeak.trajectory_report(Dyn(), rate, times, poses)
    assert r["peak_dps"][0] == pytest.approx(np.degrees(20.0), rel=1e-3)
    assert r["binder"]["kind"] == "rpm" and r["binder"]["leg"] == 0 and r["util"] is None


def test_a_sampled_path_below_the_ceiling_is_bound_by_torque_with_the_plans_share():
    """Real Dynamics (the rig) on a slow sway: no leg at the speed ceiling, so the binder is the torque share, a fraction of the plan's bound."""
    from host.dynamics import Dynamics
    from host.realtwin import rig_of

    rate = 800.0
    dyn = Dynamics(rig_of())
    times = np.arange(int(0.6 * rate) + 1) / rate
    poses = [np.array([0, 0, 2.0 * np.sin(np.pi * t / 0.6), 0, 0, 0]) for t in times]
    r = planpeak.trajectory_report(dyn, rate, times, poses)
    assert r["binder"]["kind"] == "torque" and 0 < r["util"] < 1
    assert max(r["peak_dps"]) < r["ceiling_dps"]


def test_the_script_certify_result_is_a_report_of_its_trajectory():
    from host import realscripts
    from host.realtwin import rig_of

    rep = realscripts.script_report(rig_of(), {"scale": 0.25, "secs": 1.0, "taper": 0.5}, [0.0] * 6, 800.0)
    assert set(rep) == {"peak_dps", "ceiling_dps", "binder", "util"} and len(rep["peak_dps"]) == 6
    assert all(np.isfinite(rep["peak_dps"])) and rep["peak_dps"] != [0.0] * 6
