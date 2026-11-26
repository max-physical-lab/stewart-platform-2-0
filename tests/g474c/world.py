"""Two machines that must behave alike: the Python G474 (host/firmware.py, the spec) and the C core (host/emu/world.py World), each
over its own copy of the same six SERVO42D models (balance/drive.py Drive, clocked) on balance/can.py buses, with a crude shaft under
each drive (a unit inertia: the plant's mechanics are not what is compared). Same host frames, same power commands, same faults
injected; what the drives are sent and what the firmware holds are compared step by step.

The drives' reads are whole encoder counts (the sim does not quantize them; the real 0x31/0x35 do, and the C core can only see
counts), in both worlds."""

from __future__ import annotations

import numpy as np

from host.emu.plants import CrudePlant
from host.emu.world import tap
from host.firmware import G474, Calibration

N = 6


def cal_and_start(clocks, rng):
    """(abs0, calibration, theta0): the magnets' angles, what the factory measured (landing within the
    window), the shafts' start (lying at their landing)."""
    abs0 = np.linspace(0.3, 5.9, N)
    land_true = rng.uniform(-0.08, -0.02, N)
    cal = Calibration(abs0, land_true + rng.uniform(-0.08, 0.08, N))
    return abs0, cal, 16.0 * land_true


class PyWorld:
    name = "py"

    def __init__(self, abs0, cal, theta0, clocks, **delivery):
        self.log: list = []
        self.p = CrudePlant(abs0, clocks, theta0, self.log)
        self.fw = G474(self.p, cal, 3000, 0, 100.0, **delivery)
        self.wlog: list = []
        tap(self.fw.bus, self.wlog)

    def usb(self, q, tag):
        self.fw.usb(q, tag)

    def power(self, action: str):
        try:
            self.fw.power(action)
            return ""
        except ValueError as e:
            return str(e)

    def step(self):
        self.fw.pre_step()
        self.p.step()
        self.fw.post_step()

    def snap(self) -> dict:
        fw = self.fw
        return {"state": fw.state, "fault": fw.fault or "", "drives": list(fw.drives), "c": fw.c.copy(), "q": fw.q.copy(),
                "t_read": fw.t_read.copy(), "target": fw._target.copy(), "slot_t": fw.slot_t.copy(),
                "send_at": fw.send_at.copy(), "slot_k": fw.slot_k.copy(), "skips": fw.skips.copy(),
                "asks": fw.asks.copy(), "epoch": fw.epoch.copy(), "misses": fw.misses.copy(), "tim_k": fw.tim_k,
                "locked": [t.locked for t in fw.ticks], "period": [t.period for t in fw.ticks],
                "phase": [t.phase for t in fw.ticks], "booted": len(fw.booted), "enabled": fw.enabled.copy(),
                "tripped": fw.tripped.copy(), "usb_t": fw.usb_t}
