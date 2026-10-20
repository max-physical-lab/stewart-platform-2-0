"""host/modes.py Balance.frame: a frame stamped later than it arrived (a clock offset) must not run the filter ahead of the host."""

import json
from types import SimpleNamespace

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from balance.sensor import Frame
from host.modes import Balance
from space.scene import ASSETS


def test_a_stamp_ahead_of_the_frames_arrival_is_clamped_to_it():
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, r = Camera(rig), BALLS["golf"].radius * 1e3
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), belief=lambda t: (R, x))
    bal = Balance(lambda t, est: np.zeros(6), BALLS["golf"].k, r, cam, base=host.setpoint)
    p = x + np.array([40.0, 10.0, cam.plate_top + r])
    bal.pose(0.0, host)
    bal.frame(Frame(0.045, 0.03, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)  # stamped 15 ms after it arrived
    assert bal.est.x is not None and bal.est.t <= 0.03 + 1e-12
    bal.pose(0.04, host)  # the host's next tick: the filter is not ahead of it
