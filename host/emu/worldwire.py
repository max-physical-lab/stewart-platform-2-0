"""The emulated machine's world report and disturbances: host/world/disturb.py's Disturber and the frame's `sim` block on
the emulator's plant (the inner plant.plant.Plant: needs --plant mujoco).

`disturb <json>` lines on stdin (host/emu/emuworld.py: the page's sim.disturb, undisturb and stream as they are, with `band`, Balance's
settle band while it runs) are answered by one EMU_DISTURB line (the event's id, or why not). The responses are sampled on the
plant's clock (Disturber.tick, each SAMPLE s while one is open) against the pose the drives are told: forward kinematics of the
crank angles the firmware's TARGETs were admitted at, less the encoders' zero error, the firmware's fault beside it. Every
FRAME s of plant time an EMU_WORLD line carries what only a simulation knows: the ball, the drives' peak load since the last, the
disturbances' frame, how fast the emulator ran (rt, rtMax: host/emu/emulator.py Emulator.pace) (the host keeps the latest: EmuProcess.world)."""

from __future__ import annotations

import json
import math
from collections.abc import Callable

import numpy as np

from kin.crank import ZERO
from host.world.disturb import SAMPLE, Disturber
from host.world.readout import Readout, ball_block

FRAME = 1 / 30  # plant s between two EMU_WORLD lines (host/served/realframe.py FRAME_HZ: the real hub's frame rate)
CMD = 19  # the app's count(): leg i's `cmd`, the crank angle its last TARGET was admitted at, in the firmware's own frame (crank + the
# encoders' zero error; firmware/g474/test/sim_app.c sa_get). Not the core's get(6), `target`: the drive's F5 motor angle, N (q - c).


class WorldWire:
    def __init__(self, world, plant, seed: int, ik, err):
        """world: the emulator's (host/emu/world.py: its firmware); plant: the inner Plant; ik: the host's IK in the encoders' frame
        (plant/plant.py `host_ik`: CAD's, or the identified machine's with its backlash); err: the encoders' zero error
        (host/emu/board.py Rig.err: the firmware's q is crank + err)."""
        self.world, self.plant, self.ik, self.err = world, plant, ik, np.asarray(err, float)
        self.d = Disturber(plant)
        self.rng = np.random.default_rng([seed, 11])  # (the disturbances' draws: their own stream)
        self.told, self.next_frame = ZERO.copy(), plant.t
        self.pace = lambda: {}  # the emulator's (host/emu/emulator.py Emulator.pace: rt, rtMax), set when it serves
        self.out: Callable[[dict], None] = lambda report: print(
            "EMU_WORLD " + json.dumps(report), flush=True
        )  # the host reads the line (a test keeps the dict)

    def setpoint(self) -> np.ndarray | None:
        """The pose the drives are told now (None: a leg has no target yet, or the targets are no pose: the firmware admits whatever a
        host sends within its slew limit, and a report must never take the emulator down)."""
        q = np.array([self.world.fw.count(CMD, i) for i in range(self.ik.n)]) - self.err
        if not np.isfinite(q).all():
            return None
        try:
            self.told = self.ik.forward(q, self.told)
        except ValueError:
            return None
        return self.told

    def fault(self) -> str | None:
        st = self.world.fw.status(self.plant.t)
        return st["fault"] if st["has_fault"] else None

    def command(self, msg: dict) -> dict:
        """One page command (sim.disturb, undisturb, stream): {"id"} of a new event, {} done, or {"refused"}."""
        d, p, act = self.d, self.plant, msg["action"]
        try:
            if act == "stream":
                d.stream(msg.get("id"), msg.get("vec"), msg.get("end") is True)
                return {}
            if act != "disturb":
                d.stop(msg.get("id"))
                return {}
            band = msg.pop("band", None)
            if (sp := self.setpoint()) is not None:  # the baseline has now in it (host/world/disturb.py command)
                d.note(p.t, Readout(p).read()[0] - sp)
            return {"id": d.start(msg, self.rng, None if band is None else (tuple(band[0]), float(band[1])))["id"]}
        except ValueError as e:  # (host/base/refused.py Refused is one: said, the emulator goes on)
            return {"refused": f"{act}: {e}"}

    def next_event(self) -> float:
        """Plant s of the next thing this wire does (a sample of an open response, a frame): the world advances no further."""
        d = self.d
        sample = (d.grid + 1) * SAMPLE if d.open() or d.loads() else math.inf
        return min(sample, self.next_frame)

    def pump(self) -> None:
        """A sample if one is due; a frame if one is due."""
        d, p = self.d, self.plant
        if (d.open() or d.loads()) and (sp := self.setpoint()) is not None:
            d.tick(p, sp, self.fault)
        if p.t + 1e-12 < self.next_frame:
            return
        self.next_frame = p.t + FRAME
        load = p.take_load()
        if (sp := self.setpoint()) is not None:  # the next event's baseline window (host/world/disturb.py observe)
            d.note(p.t, Readout(p).read()[0] - sp)
        d.carry = max(d.carry, float(np.max(load))) if d.open() else 0.0
        report = {"t": p.t, "ball": ball_block(p), "radius": p.ball.radius_mm, "load": load.tolist(), "disturb": d.frame(), **self.pace()}
        self.out(report)
