"""host/host.py Host.frame: a frame stamped later than it arrived (a clock offset) is clamped to its arrival, so no mode's filter runs ahead of the host."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from balance.sensor import Frame
from host.host import Host
from host.modes import Balance

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"


def test_a_stamp_ahead_of_the_frames_arrival_is_clamped_to_it():
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, r = Camera(rig), BALLS["golf"].radius * 1e3
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    p = x + np.array([40.0, 10.0, cam.plate_top + r])
    seen = []
    host = Host(rig)
    host.mode = SimpleNamespace(pose=lambda t, h: np.zeros(6), frame=lambda f, h: seen.append(f))  # pyright: ignore[reportAttributeAccessIssue]  # a stub mode
    host.frame(Frame(0.045, 0.03, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)))  # stamped 15 ms after it arrived
    host.frame(Frame(0.02, 0.03, None, np.zeros(2)))  # an ordinary one is as it was
    assert [f.t for f in seen] == [0.03, 0.02]
    bal = Balance(lambda t, est: np.zeros(6), BALLS["golf"].k, r, cam, base=np.array([0.0, 0, 30, 0, 0, 0]))
    host.setpoint = np.array([0.0, 0, 30, 0, 0, 0])
    bal.pose(0.0, host)
    bal.frame(seen[0], SimpleNamespace(setpoint=host.setpoint, belief=lambda t: (R, x)))
    bal.pose(0.04, host)  # the host's next tick: the filter is not ahead of it
