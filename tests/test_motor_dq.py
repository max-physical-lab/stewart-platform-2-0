"""The dq motor model (balance/motor_dq.py) against the bench's fitted
constant-power ceiling, and its opt-in use in the plant (Plant(vdc=…))."""

import numpy as np
import pytest

from balance.motor_dq import implied_vdc, torque
from balance.plant import Plant
from balance.servo import RPM, ceiling, load, with_vdc


@pytest.fixture(scope="module")
def servo():
    return load()


def test_the_bench_implies_a_12_v_supply_and_matches_the_fitted_power_there(servo):
    p, fixed = servo
    fit = implied_vdc(fixed["evidence"]["tw_n4"], fixed["tau_max"])
    assert 10 < fit["vdc"] < 14 and fit["rms_up"] < 0.05  # 11.8 V, 2.5 % measured
    w = np.array([500, 770, 1000, 1250, 1500]) * RPM  # the bench's voltage-limited band
    dq = torque(w, fit["vdc"], tau_cap=fixed["tau_max"])
    assert dq == pytest.approx(np.minimum(fixed["p_acc_W"] / w, fixed["tau_max"]), rel=0.06)
    assert torque(0.0, fit["vdc"], tau_cap=fixed["tau_max"])[0] == fixed["tau_max"]  # standstill: the iron's cap


def test_more_supply_buys_torque_at_speed_and_none_at_standstill(servo):
    _, fixed = servo
    w = np.linspace(0, 3000, 31) * RPM
    lo, hi = torque(w, 12.0, tau_cap=fixed["tau_max"]), torque(w, 24.0, tau_cap=fixed["tau_max"])
    assert (hi >= lo - 1e-12).all() and hi[0] == lo[0] and hi[13] > 2 * lo[13]  # 1300 RPM
    assert (np.diff(lo) <= 1e-12).all()  # falls with speed
    assert (torque(w, 12.0, braking=True) >= torque(w, 12.0) - 1e-12).all()  # the back-EMF helps a brake


def test_the_plant_takes_the_dq_ceiling_on_the_accelerating_side_only(servo):
    p, fixed = servo
    q = with_vdc(p, fixed, 24.0)
    w = 1250 * RPM
    assert ceiling(q, 1.0, w) > 2 * ceiling(p, 1.0, w)  # accelerating: 24 V vs the bench's ~12 V
    assert ceiling(q, -1.0, w) == ceiling(p, -1.0, w)  # braking: the fitted pbrk
    assert ceiling(q, 1.0, 0.0) == p["amax"]
    assert Plant(None, vdc=24.0).servo_p["vdc"] == 24.0 and "dq" not in Plant(None).servo_p
