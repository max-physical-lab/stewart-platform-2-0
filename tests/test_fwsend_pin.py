"""The locked F5 delivery's output pinned bit for bit (host/fwsend.py,
fwslots.py, fwplay.py): every frame the G474 puts on a bus (drive, plant
time, bytes; an F5's target and speed field), each drive's fitted tick, and
the plant's final state, hashed, on the live machine's configuration (clocked
drives over the buses, USB link, a 1 Hz yaw sweep), with two drives' fits
thrown off mid-run (a reply half a tick off: re-acquired). The numba plant (the live
session's, banked buses: its kernel sends the routine slot frames, balance/f5slots.py) and the
Python one (host/delivery.py's); the frames from the firmware's log (host/fwkernel.py). Two
machines: the live one, and a busy one (a read every gap, pattern 10: drives yielding their
reads, staggered; fwslots' slot frames aimed at 0.35 of a tick (a lock's first slot still from
fwsend's own AIM, 0.75): skipped, held for replies) whose
branches the live one seldom takes. A speed-up of the delivery must not change a bit; a
change of what it sends re-pins DIGESTS (and reruns host.delivery: web/assets/delivery.json)."""

import hashlib

import numpy as np
import pytest

from host import fwslots
from balance.plant import Plant
from host.delivery import RATE, quiet_usb
from host.host import Follow, Host
from host.machine import SimMachine, machine_clocks
from host.runner import Runner
from host.usb import Link

pytestmark = [pytest.mark.pinned, pytest.mark.usefixtures("single_rate")]  # digests of this Mac's rounding: tools/cloud-run.sh leaves it out (-m 'not pinned')

DIGESTS = {  # sha256 of the trace (both plants: same bits); re-pinned for A30 (TIM reads, REPLY_PROC, G474-clock stamps)
    "live": "d917627f6d3d584520bfbf6f426db0491ae50eae9ec575773ff1689e99e5666d",
    "busy": "7704d87936b7cb2c7d4f430ed9dae36b01cc10feb910c94059966cf977e2a651",
}
MACHINES = {"live": {}, "busy": {"pattern": 10}}
AIMS = {"live": fwslots.AIM, "busy": 0.35}


def trace(fast: bool, machine: str = "live", seed: int = 4) -> str:
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant("golf", clocks=clocks, fast=fast)
    m = SimMachine(p, tim=tim, **MACHINES[machine])
    host = Host(p.rig, RATE)
    link = Link(np.random.default_rng(rng.integers(2**63)), (tim[0], p.t + tim[1]), m.status())
    run = Runner(host, m, link=link)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    fw = m.fw
    fw.log(20000)
    with quiet_usb():
        run.advance(0.8)
        for i in (1, 4):  # a reply half a tick off its fit: the fit starts again there (Tick.sample LOST)
            tk = fw.ticks[i]
            tk.sample(tk.time(tk.index(m.fw._local(p.t))) + 0.5 * tk.period)
        run.advance(1.3)
    ticks = [(tk.phase, tk.period, tk.locked) for tk in fw.ticks]
    h = hashlib.sha256(fw.logged().tobytes())
    h.update(np.array(ticks, float).tobytes())
    h.update(np.concatenate([p.d.qpos, p.d.qvel]).tobytes())
    return h.hexdigest()


@pytest.mark.parametrize("machine", ["live", "busy"])
@pytest.mark.parametrize("fast", [True, False])
def test_the_locked_delivery_sends_exactly_what_it_sent(fast, machine, monkeypatch):
    monkeypatch.setattr(fwslots, "AIM", AIMS[machine])
    assert trace(fast, machine) == DIGESTS[machine]
