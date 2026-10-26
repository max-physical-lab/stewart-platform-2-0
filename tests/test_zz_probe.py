"""PROBE (to be deleted): does power('stop') sag the plate in the plain SimMachine, no link involved?"""

import numpy as np

from balance.plant import Plant
from host.host import Hold, Host
from host.machine import SimMachine, machine_clocks
from host.runner import Runner


def test_probe_stop_sag():
    clocks, tim = machine_clocks(np.random.default_rng(5))
    p = Plant(None, clocks=clocks)
    m = SimMachine(p, tim=tim)
    host = Host(p.rig, 800.0)
    host.mode = Hold(p.home)
    run = Runner(host, m)
    run.advance(p.t + 3.0)
    before = host.measured().copy()
    m.power("stop")
    run.advance(p.t + 1.0)
    after = host.measured().copy()
    print("\nPROBE before", before.round(3).tolist(), "state", m.status().state, "after", after.round(3).tolist(), "plant pose", p.pose().round(3).tolist())
