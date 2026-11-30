"""SimMachine's interface (host/machine.py) over the C firmware: the G474's own code (host/emu/applib.py AppC, the hardened build) and
its six drives on the CAN buses (host/emu/world.py) over the MuJoCo plant, in a process of its own time (no pty, no wall clock): the
machine a Runner (host/runner.py) steps, in place of the Python firmware (host/firmware.py) that is being retired (E4).

Booted (`booted`, SimMachine's powered plant): the real firmware refuses drives found enabled at power-up (their crank angle unknown:
"enabled at power-up … qok 0"), so a booted machine is made the way the bench makes one, CONFIG then Enable, with the platform held
at pose 0 by a fixture while it boots (MuJoCo's gravity off: the unpowered plant starts at pose 0 and nothing falls) and let go once
the drives hold it (0.1 s of plant time; measured 11-30). Until the first `send` a stand-in host holds pose 0 (host/emu/rig.py Ghost:
the firmware faults a PC silent for 250 ms).

What the host is told is the firmware's: `status` reads its core (sa_core_status), `power` is a POWER frame and a refusal is its REPLY's
words (ValueError, as SimMachine's). The encoders' zero error is the magnets' (rig.build's `err`, known to the host: `calib`); a zero
error hidden from the host (`set_zero`, `level`: SimMachine's, q = crank − zero) is the magnets moved by it before the machine boots
(the boot waits for the first call that needs it, so a study sets it first, as with SimMachine).
"""

from __future__ import annotations

import math

import numpy as np

from host import usb as usb_m
from host.usb import Link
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

    def __init__(self, ball: str | None = "golf", seed: int = 0, booted: bool = True, jitter=R.JITTER, plant=None, tim=None,
                 usb: bool = False, **plant_kw):
        """`plant`: a Plant the caller built (its magnets and clocks are its own; `ball`, `plant_kw` unused), not yet stepped
        if `booted`; else one drawn from `seed` (the magnets, the drives' clocks) with `ball` and Plant's `plant_kw`. `booted`:
        booted on (the fixture's boot) at the first call that needs the firmware; else a cold G474 until `configure`. `tim`: the
        G474's F5 timer (period s, phase s), default drawn with the drives' clocks (host/machine.py machine_clocks). `usb`: a
        TARGET reaches the G474 over the PC's USB (host/usb.py: its tick's jitter, the frame's latency; drawn from `seed`), else
        on the host's own step."""
        rng = np.random.default_rng(seed)
        (clocks, drawn), abs0, self.log = machine_clocks(rng), rng.uniform(0, 2 * math.pi, 6), []
        tim = drawn if tim is None else tim
        if plant is None:
            mp = MujocoPlant(abs0, clocks, self.log, ball, powered=False, **plant_kw)
        else:
            if plant_kw:
                raise ValueError(f"CMachine: Plant arguments {sorted(plant_kw)} with a plant already built")
            if booted and plant.s:
                raise ValueError(f"CMachine: the plant has run {plant.s} steps; a booted one starts at rest at pose 0 (or booted=False)")
            mp = MujocoPlant.around(plant, self.log)
            abs0 = np.array([dv.abs0 for dv in plant.drives])
        self.plant, self.abs0 = mp.plant, abs0  # balance/plant.py Plant: what a Runner steps and reads
        self.err = (abs0 / 16 + TURN / 2) % TURN - TURN / 2  # the encoders' zero error the host knows: q = crank + err (rig.build's)
        self.zero = np.zeros(6)  # the one it does not (set_zero)
        self.calib = self._calib()
        self.app = A.AppC(mp.t, 0, fw_id=R.FW_ID, tim=tim, hardened=True, fifo=R.FIFO, lib=None)
        self.world = SettingsWorld(abs0, None, None, clocks, fw=self.app, plant=lambda _: mp, log=self.log, jitter=jitter, seed=seed)
        self.rig = R.Rig(self.world, self.app, self.calib, self.err, None, {"fifo": R.FIFO, "lib": None})
        self.seq = 0
        self.down = None if not usb else usb_m.Pipe(usb_m.Draws(np.random.default_rng(rng.integers(2**63))))
        self.jitter = np.random.default_rng(rng.integers(2**63)) if usb else None  # the PC tick's σ (usb.TICK_JITTER)
        self.boot_on, self.configured = booted, False  # (`_up`: booted on at the first call that needs the firmware)

    def _calib(self) -> Calib:
        """The CONFIG: the homing turns of the magnets as they are (a hidden zero error moved them), the zero error the host knows."""
        abs0 = np.array([dv.abs0 for dv in self.plant.drives])
        land = self.plant.cranks()[0] - self.plant.q0
        frac = ((16 * land + abs0) % (2 * math.pi)) / 16
        turns = np.round((land + (abs0 / 16 + TURN / 2) % TURN - TURN / 2 - frac) / TURN).astype(int)
        return Calib(IDENTITY.legmap, IDENTITY.sign, tuple(int(k) for k in turns), tuple(float(-e) for e in self.err))

    def set_zero(self, zero) -> None:
        """A zero error hidden from the host (crank rad a leg; SimMachine's: q = crank − zero), before the machine boots."""
        if self.configured:
            raise ValueError("CMachine.set_zero: only before the machine boots (the magnets move with it; a booted G474 would see a jump)")
        self.zero = np.asarray(zero, float)
        for dv, a, z in zip(self.plant.drives, self.abs0, self.zero, strict=True):
            dv.abs0 = (a - self.plant.ratio * z) % (2 * math.pi)
        self.calib = self._calib()

    def level(self, roll: float, pitch: float, extra=None, z: float = 0.0) -> None:
        """SimMachine.level: pose 0 mis-levelled by (roll, pitch) deg and `z` mm, `extra` crank rad on top, as a hidden zero error."""
        from kin.crank import CrankIK

        p = self.plant
        zero = CrankIK(p.rig).solve([0, 0, z, roll, pitch, 0], p.q0) - p.q0
        self.set_zero(zero if extra is None else zero + np.asarray(extra, float))

    def boot(self) -> "CMachine":
        """Boot now (else the first call that needs the firmware does): a study that times from the booted machine starts here."""
        self._up()
        return self

    def calibrate_host(self, host) -> None:
        """The host's calibration of this machine: the magnets' zero error (a homed machine's; not the hidden one, set_zero)."""
        host.cal = np.array(self.calib.zero, float)
        host.trim = host.cal.copy()

    def configure(self) -> "CMachine":
        """A cold boot, as the hub boots the bench: CONFIG (the homing turns of the magnets where the legs stand now) -> `off`; the
        drives stay off. Until the first `send` a stand-in host speaks for the PC (rig.Ghost: it holds the legs where they read)."""
        if self.configured:
            raise ValueError("CMachine.configure: the G474 is configured already")
        self.configured = True
        self.calib = self._calib()
        w = self.world
        self.app.rx(w.p.t, wire.encode(self.calib.config(self._seq())))
        w._emit()
        self.rig.ghost = R.Ghost(self.rig, w.p.cranks() + self.err)
        R._wait(self.rig, "off", BOOT_LIMIT, self.rig.ghost)
        self.app.up_bytes()  # (nobody was reading: the boot's frames are not a host's)
        return self

    def _up(self) -> None:
        if self.boot_on and not self.configured:
            self._boot()

    def _boot(self) -> None:
        """CONFIG and Enable with the platform held at pose 0 (gravity off), then let go: the drives hold it."""
        g = self.plant.m.opt.gravity.copy()
        self.plant.m.opt.gravity[:] = 0
        try:
            self.configure()
            t_on = self.plant.t
            self.power("enable")
            R._wait(self.rig, "on", BOOT_LIMIT, self.rig.ghost)
            # `on` comes before each drive's own arming ends (its ZERO, then its F5 stream): held until every leg streams (let go
            # sooner, the weight moved two legs still arming and their stream began 70 ms late, a step: measured 11-30)
            while {e[1] for e in self.log if e[0] >= t_on and e[2] == "f5"} != set(range(self.plant.n)):
                if self.plant.t > t_on + BOOT_LIMIT:
                    raise RuntimeError(f"CMachine: a drive never streamed within {BOOT_LIMIT} s of the enable")
                self.step()
        finally:
            self.plant.m.opt.gravity[:] = g
        self.app.up_bytes()

    def _seq(self) -> int:
        self.seq = (self.seq + 1) & 0xFFFF
        return self.seq

    @property
    def t(self) -> float:
        return self.plant.t

    # ---- the host's side (SimMachine's interface) ----
    def send(self, q, t: float | None = None) -> None:
        """Crank angles for host time t (the TARGET's tag): a USB frame into the firmware now (`usb`: when the pipe brings it)."""
        self._up()
        self.rig.ghost = None  # a real host speaks: the stand-in stops
        frame = wire.encode(wire.Target(self.plant.t if t is None else t, np.asarray(q, float)))
        if self.down is None:
            self.app.rx(self.plant.t, frame)
            self.world._emit()
        else:
            assert self.jitter is not None
            self.down.put(self.plant.t + self.jitter.normal(0.0, usb_m.TICK_JITTER), frame)

    def power(self, action: str) -> None:
        """A POWER frame; its REPLY refused -> ValueError with the firmware's words."""
        self._up()
        self.app.up_bytes()  # (what was there is no answer to this)
        seq = self._seq()
        self.app.rx(self.plant.t, wire.encode(wire.PowerCmd(seq, action, None)))
        self.world._emit()
        for m in self.app.messages():
            if isinstance(m, wire.Reply) and m.seq == seq and not m.ok:
                raise ValueError(m.text)

    def fields(self) -> tuple:
        self._up()
        st = self.app.status(self.plant.t)
        return wire.STATES[st["state"]], tuple(DRIVE_NAME[d] for d in st["drives"]), st["fault"] or None, st["clearable"]

    def status(self) -> Status:
        self._up()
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
        self._up()
        w = self.world
        t = w.now = self.plant.t
        if self.rig.ghost is not None:
            self.rig.ghost.feed(t)
        if self.down is not None and t >= self.down.next:
            for frame in self.down.take(t):
                self.app.rx(t, frame)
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
        self._up()
        due = [self.app.next_wake, *(b.next for b in self.world.buses), math.inf if self.down is None else self.down.next]
        if self.rig.ghost is not None:
            due.append(self.rig.ghost.next_due())
        return min(due), NO_SLOT, None

    def idled(self, wake: float) -> None:
        pass


def wired(plant, tim, rng: np.random.Generator, booted: bool = True) -> tuple[CMachine, Link]:
    """The live machine around `plant` (its drives on clocks from machine_clocks; not yet stepped if `booted`): the C firmware on its
    F5 timer `tim` and its USB link to the PC (host/usb.py: the PC's tick, both pipes), drawn from `rng`. `booted`: booted on at pose
    0 (the fixture's boot); else a cold G474 configured where the legs lie (`off`, the drives off). The host's calibration of it:
    `calibrate_host` (the magnets' zero error). The one wiring of the balance lag's fit (balance/loop.py fit_lag) and the shadow."""
    m = CMachine(plant=plant, seed=int(rng.integers(2**31)), booted=booted, tim=tim)
    m.boot() if booted else m.configure()
    return m, Link(np.random.default_rng(rng.integers(2**63)), (tim[0], plant.t + tim[1]), m.status())
