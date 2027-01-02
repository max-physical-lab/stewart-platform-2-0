"""hwc/motor/emu/servo.py with_vdc: the dq ceiling table built in blocks of speeds (_by_rows) against the table built in one call (the oracle here,
the code before the blocks): the same bits, for the machine's supply and others. Broken variants: a block that drops its last row
fails the shape; a table joined from a block that is off by one speed fails the bits."""

from __future__ import annotations

import numpy as np
import pytest

from hwc.motor.emu import servo
from hw.supply import MACHINE_VDC
from hwc.motor.emu.motor_dq import kt_bench, torque


def _whole(p: dict, fixed: dict, vdc: float) -> tuple[list, list]:
    """The dq table's acc and brk lists as with_vdc built them with one torque call per term over every speed."""
    w = np.linspace(0.0, servo.DQ_RPM * servo.RPM, servo.DQ_N)
    kt, cap, j0 = kt_bench(fixed), fixed["tau_max"], fixed["j0"]
    acc = torque(w, vdc, kt, tau_cap=cap) / j0
    scale = torque(w, vdc, kt, braking=True) / torque(w, fixed["bench_vdc"], kt, braking=True)
    brk = np.minimum(p["pbrk"] / np.maximum(w, 1e-6) * scale, p["amax"])
    return acc.tolist(), brk.tolist()


@pytest.mark.parametrize("vdc", [MACHINE_VDC, 12.0, 13.55, 30.0, 48.0])
def test_the_blocked_dq_table_is_the_whole_one_bit_for_bit(vdc):
    p, fixed = servo.load()
    out = servo.with_vdc(p, fixed, vdc)
    acc, brk = _whole(p, fixed, vdc)
    assert len(out["dq"][1]) == len(acc) == servo.DQ_N
    assert np.array_equal(np.array(out["dq"][1]), np.array(acc))
    assert np.array_equal(np.array(out["dq"][2]), np.array(brk))
    assert out["dq"][0] == float(np.linspace(0.0, servo.DQ_RPM * servo.RPM, servo.DQ_N)[1])
