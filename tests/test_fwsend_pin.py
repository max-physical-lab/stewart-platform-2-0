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
change of what it sends re-records the goldens (and reruns host.delivery: web/assets/delivery.json)."""

SELECTED_BY = ("web/assets/stewart.xml", "web/assets/rig.json", "web/assets/servo.json", "web/assets/delivery.json", "twin/materials.json")  # the plant and its timing: a rebuild changes the trace, so the goldens must run (face-slack turned this red unseen)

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

# class (c): the digest of the trace is this platform's golden (tests/goldens/<key>/, tests/goldens.py: a platform
# without one fails, "record with --force-regen"); the numba plant and the Python one agree in-process (class b).
# Re-pin for a change of what the delivery sends: --force-regen on each platform (and rerun host.delivery).
pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)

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
def test_the_locked_delivery_sends_exactly_what_it_sent(fast, machine, monkeypatch, golden):
    monkeypatch.setattr(fwslots, "AIM", AIMS[machine])
    golden(machine, trace(fast, machine))  # both plants: the same bits, so the same golden
