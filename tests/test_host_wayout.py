"""Every mode from a rest outside the motion space (host/safety.py way out,
host/escape.py, host/plan.py plan_path): the machine let go at a large yaw
collapses onto its parts; enabled there, Move, Balance and Script each take a
certified way out home and get there, Stream one into the space (it needs
only to be in: its first point in, no route). And the way out of felix's
deploy collapse, where the straight line home presses L1's R1 stop harder."""

import numpy as np
import pytest

from host.live import Live
from host.plan import Path, plan_path

YAW = [0, 0, 0, 0, 0, 38.75]  # released there, it collapses onto its parts (tests/test_host_release.py)
DEPLOY = [-35.7, 46.2, -42.7, 3.3, 15.7, 37.0]  # felix's deploy rested there (from home: z −72.7)
HOME = [0, 0, 30, 0, 0, 0.0]


def _run(s: Live, seconds: float) -> dict:
    s.runner.advance(s.plant.t + seconds)
    s._power()
    return s._frame()


@pytest.fixture
def collapsed(rig_json):
    s = Live(rig_json, (out := []).append, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "move"})
    s._apply({"type": "move", "target": YAW, "speed": 0.5})
    _run(s, s.motion.plan.T + 0.5)  # the move, then at rest
    s._apply({"type": "power", "action": "release"})
    _run(s, 2.5)
    s._apply({"type": "power", "action": "enable"})
    _run(s, 0.3)
    assert s.safety.outside(s.host.setpoint)  # resting outside the space
    out.clear()
    return s, out


@pytest.mark.parametrize("mode", ["move", "stream", "balance", "script"])
def test_every_mode_takes_its_way_out(collapsed, mode):
    s, out = collapsed
    if mode == "move":
        s._apply({"type": "mode", "mode": "move"})
        s._apply({"type": "move", "target": HOME, "speed": 1}, page=1)
    elif mode == "script":
        s._apply({"type": "mode", "mode": "script"})
        s._apply({"type": "script", "name": "sway"})
    else:
        s._apply({"type": "mode", "mode": mode})
    assert s.mode == mode and not [m for m in out if m["type"] in ("refused", "error")]
    end = s.entering.copy() if mode == "stream" else np.array(HOME)
    f = _run(s, 4.0)  # there (a script: home, then it starts: 2.9 s in, at the measured delivery chatter)
    if mode == "stream":
        assert not s.safety.outside(end) and s.safety.anchored and np.abs(end - HOME).max() > 1  # in, not home
    if mode != "script":
        assert np.abs(np.array(f["sim"]["world"]) - end).max() < 0.2, f["sim"]["world"]
    else:
        assert f["host"]["script"]["elapsed"] > 0  # home first, then the trajectory
    assert not [m for m in out if m["type"] in ("refused", "error")]


def test_the_deploy_collapse_comes_off_its_stop_then_home(rig_json):
    from host.safety import Safety
    s = Safety()
    try:
        points = s.move(DEPLOY, HOME)
    finally:
        s.close()
    # the straight line home holds L1's crank yoke on its rod: down what it rests on first, then routed
    assert len(points) > 2 and np.allclose(points[0], DEPLOY) and np.allclose(points[-1], HOME)
    from host.motion import Motion
    plan = plan_path(Motion(rig_json, 800.0).planner, 800.0, points, 0.5)
    assert isinstance(plan, Path) and np.allclose(plan(0.0), DEPLOY) and np.allclose(plan(plan.T), HOME)
    t = 0.0
    for p in plan.plans[:-1]:  # at rest at each waypoint, the pose continuous there
        t += p.T
        assert np.allclose(plan(t - 1e-9), plan(t), atol=1e-6) and np.abs(plan.rate(t)).max() < 1e-6
