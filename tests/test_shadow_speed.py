"""The shadow's machine (host/shadow/machine.py): its F5 speed is the C firmware's, and its encoders read in the real host's
frame (crank − zero, the real STATUS.q's sign)."""

import re
from pathlib import Path

import numpy as np

from host.shadow.machine import SHADOW_F5_RPM, build, encoders

CFG = Path(__file__).resolve().parents[1] / "firmware/g474/core/fw_cfg.h"


def test_shadow_speed_is_the_c_firmwares():
    m = re.search(r"#define\s+FW_F5_RPM\s+(\d+)", CFG.read_text())
    assert m, "FW_F5_RPM not found in fw_cfg.h"
    assert int(m.group(1)) == SHADOW_F5_RPM
    _, machine = build(np.random.default_rng(0))
    assert machine.fw.speed == SHADOW_F5_RPM


def test_zero_frame_matches_host():
    z = np.radians([1.0, -2.0, 0.5, 0.0, 3.0, -1.5])
    p, machine = build(np.random.default_rng(1), cal=z)
    assert np.allclose(machine.zero, z)
    end = p.t + 0.05
    while p.t < end:  # a few reads: no target sent, the drives hold pose 0
        machine.pre_step()
        p.step()
        machine.post_step()
    truth = p.cranks()[0] - p.q0
    assert np.allclose(encoders(p, machine), truth - z)  # by hand: q_enc = crank − zero
    assert np.allclose(machine.status().q, truth - z, atol=np.radians(0.05))  # what the firmware reads, the same frame
