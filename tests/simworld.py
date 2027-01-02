"""The simulated machine in this process with the emulator's wires (host/session/siminproc.py; host/emu/worldwire.py: the disturbances
and the world report; host/emu/camwire.py: the hand and the camera), stepped as the emulator steps them (host/emu/emulator.py
_advance), without its process or a hub. The host holds pose 0 unless a test gives it a mode."""

from __future__ import annotations

import numpy as np

from host.emu.camwire import CamWire
from hwc.serve.machine.modes import Follow
from host.session.siminproc import assemble
from host.emu.worldwire import WorldWire
from host.tapes.runlog import Recorder
from hw.ball import BENCH
from hw.camera import CameraSpec
from plant.apart import Apart
from plant.plant import Plant


def stream(pose_of_t, seconds: float):
    """The host alone (no wire) streaming `pose_of_t` (s from the start -> mm, deg; host/session/host.py Follow) for `seconds` on
    the bench ball's plant: the Run (host/tapes/runlog.py) it leaves."""
    p = Plant(BENCH)
    sim = assemble(  # booted before the runner is made: the stream's clock starts after the boot's plant seconds (#556)
        np.random.default_rng(0), plant=p, usb=False, eager=True
    )
    sim.runner.on_tick.append(Apart(p).tick)  # two parts of the machine that meet end the run (plant/apart.py)
    t0 = p.t  # the stream's clock: its first tick is t0 (Follow's origin)
    sim.host.mode = Follow(pose_of_t)
    rec = Recorder().attach(sim.host, sim.machine)
    sim.runner.advance(t0 + seconds)
    return rec.run(latency=CameraSpec().latency)


class World:
    def __init__(self, seed: int = 5, ball: str = "golf"):
        self.sim = assemble(np.random.default_rng(seed), ball)
        self.plant = p = self.sim.plant
        self.wire = WorldWire(self.sim.machine.world, p, p.host_ik, self.sim.machine.err)
        self.hand = CamWire(p, None, seed)  # its frames go nowhere: a test reads the plant
        self.reports: list[dict] = []
        self.wire.out = self.reports.append

    def advance(self, seconds: float) -> dict | None:
        """`seconds` on, the wire sampling and reporting on its own schedule (the emulator's loop); the last report."""
        p, end = self.plant, self.plant.t + seconds
        while p.t < end - 1e-12:
            self.sim.runner.advance(min(end, self.wire.next_event(), self.hand.next_event()))
            self.hand.pump()
            self.wire.pump()
        return self.reports[-1] if self.reports else None

    def report(self) -> dict:
        """The next world report (at most one FRAME on)."""
        n = len(self.reports)
        while len(self.reports) == n:
            self.advance(1e-3)
        return self.reports[-1]

    def disturb(self, **msg) -> dict:
        """A page's sim.disturb as the emulator takes it: {"id"} or {"refused"}."""
        return self.wire.command({"action": "disturb", **msg})

    def command_stream(self, **msg) -> dict:
        """A page's sim.stream: {} or {"refused"}."""
        return self.wire.command({"action": "stream", **msg})

    def ball(self, act: str, **msg) -> dict | None:
        """The hand (host/world/world.py ball, as the emulator's camera wire runs it): what a drop or throw let go, else None."""
        return self.hand.ball(act, msg)
