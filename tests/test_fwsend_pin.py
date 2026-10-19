"""The locked F5 delivery's output pinned bit for bit (host/fwsend.py,
fwslots.py, fwplay.py): every frame the G474 puts on a bus (drive, plant
time, bytes; an F5's target and speed field), each drive's fitted tick, and
the plant's final state, hashed, on the live machine's configuration (clocked
drives over the buses, USB link, a 1 Hz yaw sweep), with two drives' fits
thrown off mid-run (a reply half a tick off: re-acquired). The numba plant (the live
session's, banked buses) and the Python one (host/delivery.py's). A speed-up
of the delivery must not change a bit; a change of what it sends re-pins
DIGEST (and reruns host.delivery: web/assets/delivery.json)."""

import hashlib

import numpy as np
import pytest

from balance.canbank import F5Frame
from balance.plant import Plant
from host.delivery import RATE, quiet_usb
from host.host import Follow, Host
from host.machine import SimMachine, machine_clocks
from host.runner import Runner
from host.usb import Link

DIGEST = "dbbfbdf048e294a715ba6c80921ccbfc3f086832ab7b0c4a698b99c39cb94e26"  # sha256 of the trace (both plants: same bits)


def trace(fast: bool, seed: int = 4) -> str:
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant("golf", clocks=clocks, fast=fast)
    m = SimMachine(p, tim=tim)
    host = Host(p.rig, RATE)
    link = Link(np.random.default_rng(rng.integers(2**63)), (tim[0], p.t + tim[1]), m.status())
    run = Runner(host, m, link=link)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    fw, out, tx = m.fw, [], m.fw._tx

    def logged(i, nbytes, fn):
        f5 = (fn.x, fn.speed) if isinstance(fn, F5Frame) else (np.nan, np.nan)
        out.append((i, p.t, nbytes, *f5))
        tx(i, nbytes, fn)
    fw._tx = logged
    with quiet_usb():
        run.advance(0.8)
        for i in (1, 4):  # a reply half a tick off its fit: the fit starts again there (Tick.sample LOST)
            tk = fw.ticks[i]
            tk.sample(tk.time(tk.index(m.fw._local(p.t))) + 0.5 * tk.period)
        run.advance(1.3)
    ticks = [(tk.phase, tk.period, tk.locked) for tk in fw.ticks]
    h = hashlib.sha256(np.array(out, float).tobytes())
    h.update(np.array(ticks, float).tobytes())
    h.update(np.concatenate([p.d.qpos, p.d.qvel]).tobytes())
    return h.hexdigest()


@pytest.mark.parametrize("fast", [True, False])
def test_the_locked_delivery_sends_exactly_what_it_sent(fast):
    assert trace(fast) == DIGEST
