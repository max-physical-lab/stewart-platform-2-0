"""The dq motor model (balance/motor_dq.py) against the bench's fitted
constant-power ceiling (the bench's supply: 12–14 V by this inference), and
the machine's 24 V in the plant and the host's budget (MACHINE_VDC)."""

import numpy as np
import pytest

from balance.motor_dq import KT_DATASHEET, implied_vdc, kt_bench, torque
from balance.plant import Plant
from balance.servo import MACHINE_VDC, RPM, ceiling, load, with_vdc


@pytest.fixture(scope="module")
def servo():
    return load()


def test_the_bench_kt_is_its_low_speed_torque_per_amp(servo):
    _, fixed = servo
    kt = kt_bench(fixed)
    assert 0.18 < kt < 0.20 and kt < KT_DATASHEET  # 0.190 N·m/A at 1 A vs the holding rating's 0.235


def test_the_bench_implies_a_12_to_14_v_supply_and_matches_the_fitted_power_there(servo):
    p, fixed = servo
    kt, cap = kt_bench(fixed), fixed["tau_max"]
    fit = implied_vdc(fixed["evidence"]["tw_n4"], cap, kt)
    assert fit["vdc"] == fixed["bench_vdc"] and 12 < fit["vdc"] < 15 and fit["rms_up"] < 0.05  # 13.55 V, 2.5 %
    w = np.array([500, 770, 1000, 1250, 1500]) * RPM  # the bench's voltage-limited band
    dq = torque(w, fit["vdc"], kt, tau_cap=cap)
    assert dq == pytest.approx(np.minimum(fixed["p_acc_W"] / w, cap), rel=0.06)
    assert torque(0.0, fit["vdc"], kt, tau_cap=cap)[0] == cap  # standstill: the iron's cap


def test_more_supply_buys_torque_at_speed_and_none_at_standstill(servo):
    _, fixed = servo
    kt, cap = kt_bench(fixed), fixed["tau_max"]
    w = np.linspace(0, 3000, 31) * RPM
    lo, hi = torque(w, 13.5, kt, tau_cap=cap), torque(w, 24.0, kt, tau_cap=cap)
    assert (hi >= lo - 1e-12).all() and hi[0] == lo[0] and hi[13] > 1.8 * lo[13]  # 1300 RPM
    assert (np.diff(lo) <= 1e-12).all()  # falls with speed
    assert (torque(w, 13.5, kt, braking=True) >= torque(w, 13.5, kt) - 1e-12).all()  # the back-EMF helps a brake


def test_the_machine_runs_the_dq_ceiling_at_24_v(servo):
    p, fixed = servo
    q, at_bench = with_vdc(p, fixed, 24.0), with_vdc(p, fixed, fixed["bench_vdc"])
    for rpm in (500, 770, 1000, 1250, 1500):
        w = rpm * RPM
        assert ceiling(at_bench, 1.0, w) == pytest.approx(ceiling(p, 1.0, w), rel=0.03)  # the bench's own supply
        assert ceiling(at_bench, -1.0, w) == pytest.approx(ceiling(p, -1.0, w), rel=1e-9)
        assert ceiling(q, 1.0, w) >= ceiling(at_bench, 1.0, w) and ceiling(q, -1.0, w) >= ceiling(p, -1.0, w)
        assert ceiling(q, -1.0, w) >= ceiling(q, 1.0, w)  # braking at least accelerating, as on the bench
    assert ceiling(q, 1.0, 1250 * RPM) > 1.8 * ceiling(p, 1.0, 1250 * RPM)
    assert ceiling(q, 1.0, 0.0) == p["amax"] == ceiling(q, -1.0, 0.0)
    assert MACHINE_VDC == 24.0 and Plant(None).servo_p["vdc"] == 24.0  # the user's decision, 2026-10-19
    assert "dq" not in Plant(None, vdc=None).servo_p  # the bench's fitted ceiling (the recorded JS's)


def test_a_fit_made_on_other_motor_constants_is_refused(tmp_path):
    """servo.json records the datasheet its dq fit ran on (mech/servo_fit.py); R, L, poles and i_max set the
    ceilings and the bench supply (so the rpm cap), and load() compared only the bench Kt."""
    import json  # noqa: PLC0415

    from balance.servo import SERVO_JSON  # noqa: PLC0415

    js = json.loads(SERVO_JSON.read_text())
    path = tmp_path / "servo.json"
    path.write_text(json.dumps(js))
    load(path)  # as fitted: fine
    js["dq"]["datasheet"]["R"] += 0.1
    path.write_text(json.dumps(js))
    with pytest.raises(RuntimeError, match="other motor constants"):
        load(path)
