"""The host's motor-speed cap (hwc/motor/emu/servo.py rpm_cap, Dynamics.rpm_max):
K8's smooth ceiling at the bench's supply scaled to the machine's, within the
F5 speed field the G474 sends (machine.h FW_F5_RPM), and its stall trip derived from it."""

import math

import numpy as np
import pytest

from hwc.motor.emu.motor_dq import kt_bench, torque
from hw.supply import MACHINE_VDC
from hwc.motor.emu.servo import F5_RPM_MAX, K8_RPM, RPM, STALL_MARGIN, load, rpm_cap, smooth_rpm, stall_err, with_vdc
from host.rules.dynamics import Dynamics
from host.base.machines import const
from hw.supply import RPM_MAX
from host.rules.plan import budget


def test_the_cap_is_k8_scaled_to_24_v_less_5_percent():
    p, fixed = load()
    q = with_vdc(p, fixed, MACHINE_VDC)
    assert smooth_rpm(p, fixed) == K8_RPM == rpm_cap(p, fixed) + 100  # the bench's own: 1400 (5 % under 1500)
    assert smooth_rpm(q, fixed) == pytest.approx(K8_RPM * 24 / fixed["bench_vdc"])  # 2657
    assert rpm_cap(q, fixed) == RPM_MAX == 2500.0 <= F5_RPM_MAX
    tau = torque(RPM_MAX * RPM, MACHINE_VDC, kt_bench(fixed), tau_cap=fixed["tau_max"])[0]
    assert tau > 0.1  # N·m at the cap (0.108), against 0.010 for gravity at home through η·N


def test_the_cap_is_the_hosts_parameter(rig_json):
    assert Dynamics(rig_json).rpm_max == RPM_MAX
    slow = Dynamics(rig_json, rpm_max=1500)
    assert budget(slow, 800).w_max * slow.drive["ratio"] == pytest.approx(1500 * RPM)
    with pytest.raises(ValueError, match="F5 speed field"):
        Dynamics(rig_json, rpm_max=F5_RPM_MAX + 1)


def test_the_firmware_sends_an_f5_field_in_range_and_above_the_cap():
    assert RPM_MAX <= const("F5_RPM") <= F5_RPM_MAX  # the drive follows the host's reference, never its own speed limit


def test_the_stall_trip_is_derived_from_the_cap():
    """0x9D (machine.h FW_STALL_ERR, centidegrees) at ≥ 3× the steady lag running at the cap
    (acc = 0: ω/KP behind the reference, plus half an F5 step at 800 Hz): what
    the drive holds is what stall_err derives from the fit, a whole degree."""
    p, _ = load()
    FW_TICK, STALL_ERR = const("TICK"), math.radians(const("STALL_ERR") / 100)
    lag = RPM_MAX * RPM * (1 / p["kp"] + FW_TICK / 2)
    assert STALL_ERR == stall_err(p["kp"], FW_TICK, RPM_MAX) >= STALL_MARGIN * lag > STALL_ERR - np.radians(1)
    assert np.degrees(STALL_ERR) == pytest.approx(129)  # 3 × 42.7°


def test_the_firmwares_slew_is_the_motor_cap():
    """hwc/motor/emu/servo.py RPM_MAX owns the cap: the header's FW_RPM_MAX is a copy of it, pinned here (the core's slew
    FW_SLEW(i) is that cap through each drive's gear)."""
    assert const("RPM_MAX") == RPM_MAX
