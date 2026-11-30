"""The shadow's machine (host/shadow/machine.py): the C firmware, its encoders read in the real host's frame (crank − zero, the
real STATUS.q's sign), and a new zero (a rezero on the real machine) moves nothing."""

import numpy as np

from host.emu.cmachine import CMachine
from host.shadow.machine import build, encoders


def _hold(p, machine, s: float) -> None:
    end = p.t + s
    while p.t < end:  # no target sent: the drives hold where they are
        machine.pre_step()
        p.step()
        machine.post_step()


def test_the_shadow_runs_the_c_firmware():
    _, machine = build(np.random.default_rng(0))
    assert isinstance(machine.m, CMachine) and machine.status().state == "on"


def test_zero_frame_matches_host():
    z = np.radians([1.0, -2.0, 0.5, 0.0, 3.0, -1.5])
    p, machine = build(np.random.default_rng(1), cal=z)
    _hold(p, machine, 0.05)
    truth = p.cranks()[0] - p.q0
    assert np.allclose(encoders(p, machine), truth - z)  # by hand: q_enc = crank − zero
    assert np.allclose(machine.status().q, truth - z, atol=np.radians(0.05))  # what the firmware reads, the same frame
    machine.send(machine.status().q)
    machine.set_zero(z + np.radians(2.0))  # a rezero: the frame moves, the legs do not
    machine.send(machine.status().q)
    _hold(p, machine, 0.1)
    assert np.allclose(p.cranks()[0] - p.q0, truth, atol=np.radians(0.05))
