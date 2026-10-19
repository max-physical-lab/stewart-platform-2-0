"""The live machine on the fast plant (balance/stepper.py, batched by
host/runner.py advance) against the same machine on the Python plant
(Plant(fast=False), every step from Python): one seed, the same commands,
bit for bit — MuJoCo's state, the drives', the firmware's, every frame the
pages get. A cold machine: its fall onto the stops, the boot over the CAN
buses, enable, a move home, a balanced drop, a stop, a release."""

import functools
import json

import numpy as np
import pytest

import host.live as live_mod
from balance.plant import Plant
from host.live import Live

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)

STEPS = [  # (command or None, seconds to run after it)
    (None, 0.05), ({"type": "power", "action": "enable"}, 0.3),
    ({"type": "mode", "mode": "move"}, 0.0), ({"type": "move", "target": [0] * 6, "speed": 1}, 1.2),
    ({"type": "mode", "mode": "balance"}, 0.6),
    ({"type": "sim", "action": "drop", "xy": [20, -10], "height": 20, "v": [30, 0]}, 1.0),
    ({"type": "power", "action": "stop"}, 0.2), ({"type": "power", "action": "release"}, 0.4),
]


def _session(rig, fast: bool, monkeypatch) -> Live:
    monkeypatch.setattr(live_mod, "Plant", functools.partial(Plant, fast=fast))
    s = Live(rig, lambda m: None, seed=11)
    monkeypatch.undo()
    return s


def _state(s: Live) -> dict:
    p, fw = s.plant, s.runner.machine.fw
    d = {k: getattr(p.d, k).tobytes() for k in ("qpos", "qvel", "act", "qacc_warmstart")}
    d["drives"] = [(dv.enabled, dv.tripped, dv.theta, dv.omega, dv.zero_at, dv.delta, dv.servo.r, dv.servo.target,
                    dv.heard, dv.dropped) for dv in p.drives]
    d["fw"] = (fw.state, tuple(fw.drives), fw.fault, fw.q.tobytes(), fw.t_read.tobytes(), fw.target.tobytes(), fw.wake)
    d["s"], d["load"] = p.s, p.load.tobytes()
    return d


def test_the_fast_plant_is_the_python_plant_in_the_live_machine(rig_json, monkeypatch):
    ref, fast = _session(rig_json, False, monkeypatch), _session(rig_json, True, monkeypatch)
    assert ref.plant._stepper is None and fast.plant._stepper is not None
    for cmd, seconds in STEPS:
        frames = []
        for s in (ref, fast):
            if cmd:
                s._apply(cmd)
            s.runner.advance(s.plant.t + seconds)
            s._power()
            f = s._frame()
            f.pop("w")  # its wall clock (host/report.py)
            frames.append(json.dumps(f, sort_keys=True, default=str))
        assert _state(ref) == _state(fast), cmd
        assert frames[0] == frames[1], cmd
    assert ref.plant._stepper is None  # not rebuilt (a rebuild would take the default plant)
    f = json.loads(frames[1])
    assert f["host"]["power"]["state"] == "off" and np.isfinite(f["sim"]["world"]).all()  # the whole story ran
