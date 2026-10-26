"""The seeded session the wire golden (tests/test_wire_golden.py) and the frame-size study (tools/framesize.py) replay:
`Live(rig, seed=5)` powered, advanced 0.3 s as tests/test_page_contract.py does, 100 frames held at home (the target joints
are drawn there: host/place.py), then a Move to a pose off home for 200 more. Deterministic but for `w` (the host's wall
clock): the golden drops it."""

from __future__ import annotations

import json

from host import report
from host.live import Live
from tests.session import drive

FRAMES = 300
HOLD = 100
DT = 1 / 60  # one frame of wall at 1x
OFF = [4, 3, 6, 2, -2, 4]  # the Move's target, off home (x y z mm, roll pitch yaw deg)


def run(rig: dict) -> tuple[dict, list[dict]]:
    """(hello, FRAMES frames) of the session, each through JSON as a page would get it."""
    s = Live(rig, lambda m: None, powered=True, seed=5)
    drive(s, 0.3)
    s._power()
    hello = json.loads(json.dumps(report.hello(s)))
    frames = []
    for i in range(FRAMES):
        if i == HOLD:
            s._apply({"type": "mode", "mode": "move"})
            s._apply({"type": "move", "target": (s.plant.home + OFF).tolist(), "speed": 1})
        frames.append(json.loads(json.dumps(drive(s, DT))))
    return hello, frames
