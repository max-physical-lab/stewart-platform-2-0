"""docs/simulation.md sag row: a machine held at a commanded pose rests where gravity puts it. The fitted drives
are proportional only (no integral action, docs/simulation.md), so the settled plate sits off the pose by the
model's static sag (host/rules/dynamics.py Dynamics.sag: each crank off by g/K through Jq). The plate is rigid here: what it leans on its legs besides
(plant/sway.py, 0.15 mm at this pose) the encoders do not see and the host does not know. Measured on the live
machine (host/emu/cmachine.py), settled 0.5 s after the move."""

import json

import numpy as np
import pytest

from host.rules.dynamics import Dynamics
from host.emu.cmachine import CMachine
from host.session.host import Host
from hwc.serve.machine.modes import Follow
from core.profile import along
from host.session.runner import Runner
from space.scene import ASSETS

pytestmark = pytest.mark.slow  # runs the machine (the plant): npm test only, like the repo's other plant tests

SAG_TOL = 0.01  # mm, deg: the settled pose against pose + sag (an own cap: measured max 8e-4 on 2026-12-01, felix)
MOVE_S = 1.0  # s: a min-jerk move, slow enough not to meet the drives' ceiling
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])


def test_the_settled_machine_rests_where_the_model_sags():
    rig = json.loads((ASSETS / "rig.json").read_text())
    m = CMachine(None, seed=0, give=None)
    plant, host = m.plant, Host(rig, 800)
    m.calibrate_host(host)  # (the magnets' zero error: what a host's calibration holds)
    run = Runner(host, m)
    run.advance(plant.t + 0.5)
    host.mode = Follow(lambda t: along(FROM, TO, t / MOVE_S), MOVE_S)
    run.advance(plant.t + MOVE_S + 0.5)
    held = TO + Dynamics(rig).sag(TO)
    off = np.abs(plant.pose() - held)
    assert off.max() < SAG_TOL, off
