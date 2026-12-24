"""The stamps of camera frames against the host's ticks: a frame stamped later than it arrived (a clock offset) is clamped to
its arrival (host/session/host.py Host.frame); one exposed after its tick took the time leaves Balance's filter ahead, not broken."""

from collections import deque
from types import SimpleNamespace

import numpy as np

from hw.ball import BALLS
from hw.camera import Camera
from hw.camera import Frame
from host.session.host import Host
from host.session.modes import Balance
from space.scene import home_pose


def test_a_stamp_ahead_of_the_frames_arrival_is_clamped_to_it(rig_json):
    rig = rig_json
    cam, r = Camera(rig), BALLS["golf"].radius_mm
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    p = x + np.array([40.0, 10.0, cam.plate_top + r])
    seen = []
    host = Host(rig)
    host.mode = SimpleNamespace(pose=lambda t, h: np.zeros(6), frame=lambda f, h: seen.append(f))  # pyright: ignore[reportAttributeAccessIssue]  # a stub mode
    host.frame(
        Frame(0.045, 0.03, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r))
    )  # stamped 15 ms after it arrived
    host.frame(Frame(0.02, 0.03, None, np.zeros(2)))  # an ordinary one is as it was
    assert [f.t for f in seen] == [0.03, 0.02]
    bal = Balance(lambda t, est: np.zeros(6), BALLS["golf"].k, r, cam, base=np.array([0.0, 0, 30, 0, 0, 0]))
    host.setpoint = np.array([0.0, 0, 30, 0, 0, 0])
    bal.pose(0.0, host)
    bal.frame(seen[0], SimpleNamespace(setpoint=host.setpoint, ticks=deque(), belief=lambda t: (R, x, 0.0)))
    bal.pose(0.04, host)  # the host's next tick: the filter is not ahead of it
    assert bal.est.t == 0.04


def test_a_frame_exposed_after_the_ticks_time_leaves_the_filter_ahead_of_it(rig_json):
    rig = rig_json
    cam, r = Camera(rig), BALLS["golf"].radius_mm
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    p = x + np.array([40.0, 10.0, cam.plate_top + r])
    home = home_pose()
    bal = Balance(lambda t, est: np.zeros(6), BALLS["golf"].k, r, cam, base=home)
    host = SimpleNamespace(
        setpoint=home.copy(), ticks=deque(), belief=lambda t: (R, x, 0.0), reads=lambda t, base: None
    )
    bal.pose(0.000, host)
    for t in (
        0.004,
        0.012,
    ):  # two sightings start a track (control/ballgate.py); the second polled by the tick that took 0.01
        bal.frame(Frame(t, t, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)
    q = bal.pose(0.010, host)
    assert bal.est.t == 0.012 and np.all(np.isfinite(q))
    assert bal.ball is not None and bal.ball[0] == 0.012
    assert np.allclose(
        bal.ball[1], [40.0, 10.0], atol=1.0
    )  # the sighting's value: the ball's place on the plate (mm), not only that one was taken
