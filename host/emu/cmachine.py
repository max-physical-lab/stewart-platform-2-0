"""SimMachine's interface (host/machine.py) over the C firmware: the G474's own code (host/emu/applib.py AppC, the hardened build) and
its six drives on the CAN buses (host/emu/world.py) over the MuJoCo plant, in a process of its own time (no pty, no wall clock): the
machine a Runner (host/runner.py) steps, in place of the Python firmware (host/firmware.py) that is being retired (E4).

Booted (`booted`, SimMachine's powered plant): the real firmware refuses drives found enabled at power-up (their crank angle unknown:
"enabled at power-up … qok 0"), so a booted machine is made the way the bench makes one, CONFIG then Enable, with the platform held
at pose 0 by a fixture while it boots (MuJoCo's gravity off: the unpowered plant starts at pose 0 and nothing falls) and let go once
the drives hold it (0.1 s of plant time; measured 11-30). Until the first `send` a stand-in host holds pose 0 (host/emu/rig.py Ghost:
the firmware faults a PC silent for 250 ms).

What the host is told is the firmware's: `status` reads its core (sa_core_status), `power` is a POWER frame and a refusal is its REPLY's
words (ValueError, as SimMachine's). The encoders' zero error is the magnets' (rig.build's `err`): `set_zero`/`level` are not here yet.
"""

from __future__ import annotations

import math

import numpy as np

from host import wire
from host.calib import IDENTITY, TURN, Calib
from host.machine import Status, machine_clocks

from . import applib as A
from . import rig as R
from .plants import MujocoPlant
from .settings import SettingsWorld

DRIVE_NAME = {v: k for k, v in A.DRIVE_C.items()}  # the firmware's fw_dv order -> the wire's names
NO_SLOT = 2**62  # idle_until's step: no read slot of the Python firmware's to stop at (the C firmware's reads ride the buses)
BOOT_LIMIT = 5.0  # plant s the fixture holds for the firmware to reach `on` (0.1 s measured)


class CMachine:
    has_firmware = False  # (its HEALTH frames are not served yet: health() is empty, as SimMachine's)

    def __init__(self, ball: str | None = "golf", seed: int = 0, booted: bool = True, jitter=R.JITTER, **plant_kw):
        rng = np.random.default_rng(seed)
        clocks, abs0, self.log = machine_clocks(rng)[0], rng.uniform(0, 2 * math.pi, 6), []
        mp = MujocoPlant(abs0, clocks, self.log, ball, powered=False, **plant_kw)
        self.plant = mp.plant  # balance/plant.py Plant: what a Runner steps and reads
        land = mp.cranks()
        frac = ((16 * land + abs0) % (2 * math.pi)) / 16
        self.err = (abs0 / 16 + TURN / 2) % TURN - TURN / 2  # the encoders' zero error: q = crank + err (rig.build's)
        turns = np.round((land + self.err - frac) / TURN).astype(int)
        self.calib = Calib(IDENTITY.legmap, IDENTITY.sign, tuple(int(k) for k in turns), tuple(float(-e) for e in self.err))
        self.app = A.AppC(mp.t, 0, fw_id=R.FW_ID, hardened=True, fifo=R.FIFO, lib=None)
        self.world = SettingsWorld(abs0, None, None, clocks, fw=self.app, plant=lambda _: mp, log=self.log, jitter=jitter, seed=seed)
        self.rig = R.Rig(self.world, self.app, self.calib, self.err, None, {"fifo": R.FIFO, "lib": None})
        self.seq = 0
        if booted:
            self._boot()

    def _boot(self) -> None:
        """CONFIG and Enable with the platform held at pose 0 (gravity off), then let go: the drives hold it."""
        g = self.plant.m.opt.gravity.copy()
        self.plant.m.opt.gravity[:] = 0
        try:
            w = self.world
            self.app.rx(w.p.t, wire.encode(self.calib.config(self._seq())))
            w._emit()
            self.rig.ghost = R.Ghost(self.rig, w.p.cranks() + self.err)
            R._wait(self.rig, "off", BOOT_LIMIT, self.rig.ghost)
            self.power("enable")
            R._wait(self.rig, "on", BOOT_LIMIT, self.rig.ghost)
        finally:
            self.plant.m.opt.gravity[:] = g
        self.app.up_bytes()  # (nobody was reading: the boot's frames are not a host's)

    def _seq(self) -> int:
        self.seq = (self.seq + 1) & 0xFFFF
        return self.seq

    @property
    def t(self) -> float:
        return self.plant.t

    # ---- the host's side (SimMachine's interface) ----
    def send(self, q, t: float | None = None) -> None:
        """Crank angles for host time t (the TARGET's tag): a USB frame into the firmware now."""
        self.rig.ghost = None  # a real host speaks: the stand-in stops
        self.app.rx(self.plant.t, wire.encode(wire.Target(self.plant.t if t is None else t, np.asarray(q, float))))
        self.world._emit()

    def power(self, action: str) -> None:
        """A POWER frame; its REPLY refused -> ValueError with the firmware's words."""
        self.app.up_bytes()  # (what was there is no answer to this)
        seq = self._seq()
        self.app.rx(self.plant.t, wire.encode(wire.PowerCmd(seq, action, None)))
        self.world._emit()
        for m in self.app.messages():
            if isinstance(m, wire.Reply) and m.seq == seq and not m.ok:
                raise ValueError(m.text)

    def fields(self) -> tuple:
        st = self.app.status(self.plant.t)
        return wire.STATES[st["state"]], tuple(DRIVE_NAME[d] for d in st["drives"]), st["fault"] or None, st["clearable"]

    def status(self) -> Status:
        st = self.app.status(self.plant.t)
        return Status(st["t"], st["q"], wire.STATES[st["state"]], tuple(DRIVE_NAME[d] for d in st["drives"]), st["fault"] or None,
                      st["clearable"], st["now"], st["off"])

    def health(self) -> list:
        return []

    def take_load(self) -> np.ndarray:
        return self.plant.take_load()

    # ---- the Runner's side ----
    def pre_step(self) -> None:
        """A plant step's work before it (host/emu/world.py World.step without the plant step: the buses due, the firmware)."""
        w = self.world
        t = w.now = self.plant.t
        if self.rig.ghost is not None:
            self.rig.ghost.feed(t)
        for b in w.buses:
            if t >= b.next:
                b.step(t)
        self.app.run(t)
        w._emit()

    def post_step(self) -> None:
        pass  # (the reads come back over the buses, in pre_step)

    def step(self) -> None:
        self.pre_step()
        self.plant.step()

    def idle_until(self) -> tuple:
        """(t, s, None): nothing before t (the firmware's wake, a bus frame due, the stand-in's next frame); no kernel firmware."""
        due = [self.app.next_wake, *(b.next for b in self.world.buses)]
        if self.rig.ghost is not None:
            due.append(self.rig.ghost.next_due())
        return min(due), NO_SLOT, None

    def idled(self, wake: float) -> None:
        pass
