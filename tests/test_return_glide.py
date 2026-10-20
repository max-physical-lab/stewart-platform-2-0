"""host/returner.py: Return entered anywhere goes home and plays (it never holds an off-line setpoint)."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from host.returner import Return, target_of
from returning.limits import Sheets, sheet_pose_ab

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("off", [
    [0.0, 0.0, 0.0, 0.0, 0.0, 2e-6],  # an approach's last tick: a hair short of home
    [12.0, -8.0, -5.0, 3.0, -2.0, 4.0],  # another mode's pose (a balanced ball's tilt)
])
def test_return_goes_home_from_anywhere(off):
    Sheets()  # raises (run `npm run space`) when motion_space.json has no home.strike: a missing build product fails, it does not skip
    cam = Camera(json.loads((ROOT / "web" / "assets" / "rig.json").read_text()))
    ret = Return(BALLS["golf"], cam, target_of(cam, 30.0, 1000.0, 180.0))
    home = sheet_pose_ab(ret.z_b, 0, 0, 0)
    host = SimpleNamespace(setpoint=home + off)
    t, last = 0.0, host.setpoint
    for _ in range(2400):  # 3 s at 800 Hz, as Host.tick: the setpoint is the mode's pose
        pose = ret.pose(t, host)
        assert np.abs(pose - last).max() < 0.5, (t, pose, last)  # smooth: no step
        host.setpoint = last = pose
        t += 1 / 800
    assert ret.held is None and ret.paths is not None and ret.state(t)["phase"] == "waiting"
    assert np.abs(host.setpoint - home).max() < 1e-6
