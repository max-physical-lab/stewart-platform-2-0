"""Acceptance (contact proxies, twin/proxies.py): the live machine let go at a large yaw
falls onto its stops; the host knows where it is all the way down (FK from the encoders,
never lost, at any tick), and Enable then a move home bring it back: resting outside the
motion space, the move home is certified as a way out (host/safety.py)."""

import numpy as np

from host.live import Live

YAW = [0, 0, 0, 0, 0, 38.75]  # where streaming yaw stopped live (tests/test_contacts.py)


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


def _watch(s: Live) -> list:
    """Every tick the host was lost at (host/host.py)."""
    lost, tick = [], s.host.tick

    def watched(t, status):
        q = tick(t, status)
        if s.host.lost:
            lost.append((t, s.host.lost))
        return q
    s.host.tick = watched
    return lost


def test_released_at_a_large_yaw_it_rests_known_and_comes_home(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    lost = _watch(s)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    f = _run(s, 1.5)
    assert np.abs(np.array(f["sim"]["world"]) - YAW).max() < 0.05  # there, at rest
    s._apply({"type": "power", "action": "release"})
    f = _run(s, 2.5)
    world, host = np.array(f["sim"]["world"]), np.array(f["host"]["pose"])
    assert f["host"]["power"]["state"] == "off" and world[2] < -30  # down on its stops
    assert np.abs(world[:3] - host[:3]).max() < 0.2  # mm: the encoders' FK, 0.05 measured
    assert np.abs(world[3:] - host[3:]).max() < 0.2  # deg: 0.04 measured (a wrong branch is off by degrees)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    with np.testing.assert_raises_regex(ValueError, "outside the motion space"):
        s._apply({"type": "mode", "mode": "stream"})  # no stream from outside the space
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.5})  # a way out: leaves the contacts
    f = _run(s, 2.5)
    assert np.abs(np.array(f["sim"]["world"]) - s.plant.home).max() < 0.05  # home, mm and deg
    assert not lost, lost[:3]
