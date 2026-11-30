"""host/modes.py Balance's `see` hook and host/host.py Host.reads (rl/policy.py RLPose's encoders) are read-only:
a balancing session with the hook firing every tick is the one without it, bit for bit."""

import numpy as np

from control.balancer import Balancer
from host.live import Live
from tests.session import drive


class Seeing(Balancer):
    """The LQR as it is, plus a `see` that keeps what the host hands it."""

    seen: list = []

    def see(self, reads) -> None:
        Seeing.seen.append(reads)


def _run(rig_json) -> np.ndarray:
    s = Live(rig_json, lambda m: None, powered=True, seed=0)
    s._apply({"type": "mode", "mode": "balance"})
    drive(s, 1.5)  # home
    s._apply({"type": "sim", "action": "place"})
    rows = []
    for k in range(40):
        if k == 10:
            s._apply({"type": "sim", "action": "flick"})
        drive(s, 0.05)
        rows.append(np.r_[s.plant.t, s.host.setpoint, s.host.q, s.plant.d.qpos])  # the commands and the whole world
    return np.array(rows)


def test_the_encoder_hook_changes_nothing_the_balancer_does(rig_json, monkeypatch):
    ref = _run(rig_json)
    monkeypatch.setattr("host.automodes.Balancer", Seeing)
    Seeing.seen = []
    got = _run(rig_json)
    assert len(Seeing.seen) > 100 and any(r is not None for r in Seeing.seen)  # the hook ran, with reads
    pose, age = next(r for r in Seeing.seen if r is not None)
    assert pose.shape == (6,) and age.shape == (6,) and np.isfinite(pose).all() and (age >= 0).all()
    np.testing.assert_array_equal(got, ref)
