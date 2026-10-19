"""Acceptance (contact proxies, twin/proxies.py): the live machine let go at a large yaw
falls onto its stops; the host knows where it is all the way down (FK from the encoders,
never lost, at any tick), and Enable then a move home bring it back: resting outside the
motion space, the move home is certified as a way out (host/safety.py)."""

import numpy as np

from host.dynamics import Dynamics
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


def _at_rest(f: dict, pose, dyn: Dynamics) -> None:
    """Held at `pose`: off it by gravity's sag on the drives' stiffness alone
    (proportional: the integral action is unmeasured, docs/simulation.md), by
    the encoders to their FK's 1e-5; the plate (truth) within the plant's weld
    compliance of that (MuJoCo's soft loop closures, twin/mjcf.py WELD_SOLREF:
    0.009 mm, 0.003° at YAW; a property of the plant, not of the drives)."""
    host, world = np.array(f["host"]["pose"]), np.array(f["sim"]["world"])
    assert np.abs(host - pose - dyn.sag(pose)).max() < 1e-5, host - pose  # mm, deg: 2e-6 measured
    assert np.abs(world - host).max() < 0.02, world - host


def test_released_at_a_large_yaw_it_rests_known_and_comes_home(rig_json):
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    lost = _watch(s)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    f = _run(s, s.motion.plan.T + 0.5)  # the move, then at rest
    _at_rest(f, YAW, Dynamics(rig_json))
    s._apply({"type": "power", "action": "release"})
    f = _run(s, 2.5)
    world, host = np.array(f["sim"]["world"]), np.array(f["host"]["pose"])
    assert f["host"]["power"]["state"] == "off" and world[2] < -30  # down on its stops
    assert np.abs(world[:3] - host[:3]).max() < 0.2  # mm: the encoders' FK, 0.05 measured
    assert np.abs(world[3:] - host[3:]).max() < 0.2  # deg: 0.04 measured (a wrong branch is off by degrees)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": s.plant.home.tolist(), "speed": 0.5})  # a way out: leaves the contacts
    f = _run(s, s.motion.plan.T + 0.5)
    _at_rest(f, s.plant.home, Dynamics(rig_json))  # home
    assert not lost, lost[:3]
