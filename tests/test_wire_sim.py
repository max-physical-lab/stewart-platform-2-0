"""The wire codec (host/wire.py) changes nothing the simulated machine does beyond its stated resolution: the host's frames and
the machine's statuses pass through encode -> bytes -> decode (float32 angles, microsecond times) in a short run of the host
over SimMachine, and the plate's trajectory stays with the plain run's to far below an encoder count."""

import numpy as np

from balance.plant import Plant
from host import wire
from host.host import Follow, Host
from host.machine import SimMachine, machine_clocks
from host.runner import Runner

COUNT = 2 * np.pi / 16384 / 16  # a crank rad per encoder count (14 bit, ratio 16)


class WireMachine(SimMachine):
    """SimMachine whose send and status go through the wire."""

    def send(self, q, t=None):
        m = wire.Decoder().feed(wire.encode(wire.Target(0.0 if t is None else t, q)))[0]
        super().send(m.q, m.tag)

    def status(self):
        raw = wire.Decoder().feed(wire.encode(wire.StatusMsg(1, super().status())))[0]
        return raw.status


def _run(machine_cls):
    clocks, tim = machine_clocks(np.random.default_rng(5))
    p = Plant(None, clocks=clocks)
    m = machine_cls(p, tim=tim)
    host = Host(p.rig, 800.0)
    host.mode = Follow(lambda t: np.array([0, 0, 2 * np.sin(6 * t), 1.5 * np.sin(4 * t), 0, 0]))
    run, qs = Runner(host, m), []
    for _ in range(480):  # 0.6 s of host ticks
        run.advance(p.t + 1 / 800)
        qs.append(p.cranks()[0].copy())
    return np.array(qs), m.status()


def test_the_host_over_the_wire_follows_the_same_trajectory_as_over_python_objects():
    plain, st0 = _run(SimMachine)
    wired, st1 = _run(WireMachine)
    assert np.abs(plain).max() > 0.01  # (it moved)
    assert np.abs(plain - wired).max() < COUNT / 10, np.abs(plain - wired).max()  # tenths of an encoder count
    assert st0.state == st1.state == "on" and np.abs(st0.q - st1.q).max() < COUNT
