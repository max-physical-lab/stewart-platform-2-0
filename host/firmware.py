"""The STM32G474's firmware over the six drives, as docs/hardware/controller-g474.md
§5–6 specify it: what host/machine.py SimMachine runs on the plant, and what
the real G474 will run on the CAN buses. It knows the drives only through
their frames (balance/drive.py: F5, F3, F7, 0x92, 0x3D, 0x9D/0x98 settings)
and their reads (0x31 position, 0x35 single-turn angle, 0x3E/0x3A flags).

Crank angles (the host's, rad, 0 at home) ↔ motor angles: per drive an
origin c (the crank angle where its 0x92 zero sits), so a read r means the
crank at r/N + c and a crank target q is the F5 target N·(q − c). The
origin comes from the calibration at boot (§6 step 3: 0x35 at the known
landing pose) and is carried over every 0x92 the firmware sends.

States (`state`):
  booting   power-up: configure, find each origin, then off
  off       drives disabled, the platform where it fell (reads go on)
  enabling  0x92 → F3 1 → F5 here, per drive; on once all are enabled
  on        the host's crank angles go out as F5, 800 Hz (a silent host:
            the last target again as heartbeat; silent past USB_FAULT: fault)
  stopped   F7: every drive braked to rest and holding; the host ignored
  fault     a drive tripped (0x9D) or the host went silent: the others hold
            where they are, the host ignored
  clearing  0x3D sent to the tripped drives; stopped once they re-enable and
            are resynced (0x92 there)
Frames: with clocked drives (balance/drive.py, the live machine) each goes
over its leg's bus (balance/can.py); a read is a request served on a drive
tick and answered over the bus (one outstanding per drive, 150 ms: C2), a
reply asked before a 0x92 dropped. The flags (0x3A, 0x3E) come with each
position read (ASSUMED: the real loop rotates them with 0x31, §3). Lumped
drives (the validated models): frames act at once, reads are the truth.
Commands (`power`): enable (off, stopped), release (on, stopped; at rest:
F3 0), stop (on, enabling, fault: F7), clear (fault); others: ValueError.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from balance.can import buses
from balance.drive import REENABLE

STALL_ERR, STALL_TIME = math.radians(23), 0.202  # 0x9D (servo42d-model §6)
SILENCE = 0.3026  # s, 0x98 (§6 step 2)
TICK = 1 / 800  # s, the F5 timer
USB_FAULT = 0.25  # s without a host frame while on
REST = 0.02  # rad/s of crank: at rest, for a release
SETTLE = 0.05  # s after an F3 before its effect is checked
QUIET = 2e-3  # s after a 0x92 before the drive is read again (its read coordinates move when served: C2)
NO_REPLY = 0.15  # s a request may go unanswered (C2)
CLEAR_WAIT = REENABLE + 0.08  # s after 0x3D before the drive is enabled again (§6: wait ~1.4 s)
STATES = ("booting", "off", "enabling", "on", "stopped", "fault", "clearing")


@dataclass(frozen=True)
class Calibration:
    """What the firmware stores per drive: `abs_home` the 0x35 angle (motor
    rad) at home, `land` the crank angle (rad) the platform lands at,
    released. Good to within half a motor turn (2π/N of crank): §6 step 3."""
    abs_home: np.ndarray
    land: np.ndarray


class G474:
    def __init__(self, plant, cal: Calibration | None, speed: float, acc: int, read_hz: float, origin=None):
        """`cal` None: the drives are already on, zeroed at home, their origin
        `origin` (crank rad; the encoder zero error's negative): a booted machine."""
        self.p, self.cal, self.speed, self.acc = plant, cal, speed, acc
        self.N, n = plant.ratio, plant.n
        self.c = np.zeros(n) if origin is None else np.array(origin, float)
        every = round(1 / (read_hz * plant.m.opt.timestep))  # plant steps between a drive's reads
        self.slot = (np.arange(n) * every // n, every)  # drive i reads at s % every == slot_i
        self.t_read, self.q = np.full(n, plant.t), np.zeros(n)
        self.qd = np.zeros(n)  # crank rad/s from the last two reads (a release waits for rest)
        self.target = np.zeros(n)  # motor F5 targets in force
        self.usb_t = self.f5_t = plant.t
        self.drives = ["on" if cal is None else "off"] * n
        self.state, self.fault = ("on" if cal is None else "booting"), None
        self.due: list = []  # (t, fn): the firmware's own timed steps
        self.quiet = np.full(n, -np.inf)  # lumped: no read before this (a 0x92 in flight)
        self.enabled, self.tripped = np.zeros(n, bool), np.zeros(n, bool)  # as last read (0x3A, 0x3E)
        clocked = all(dv.clock for dv in plant.drives)
        self.bus = buses() if clocked else None
        self.wire = {leg: b for b in self.bus for leg in b.legs} if clocked else {}
        self.asked = np.full(n, np.nan)  # t a request went out, unanswered (C2)
        self.epoch = np.zeros(n, int)  # 0x92s sent: a reply from before one is stale
        self.booted, self.boot_sent = set(), False
        self._read(np.ones(n, bool), truth=True)
        if cal is None:  # booted before: configured, on, holding where it is
            self._configure()
            self.target = self.N * (self.q - self.c)

    # ---- reads ----
    def _theta(self) -> np.ndarray:
        """Each shaft now (motor rad from home): what the encoders measure."""
        p = self.p
        return self.N * (p.cranks()[0] - p.q0)

    def _read(self, which: np.ndarray, truth: bool = False) -> None:
        """0x31 and the flags of the drives `which`: over the bus, or (lumped, or
        `truth`) the encoders now."""
        if self.bus and not truth:
            for i in np.flatnonzero(which):
                self._request(i, lambda dv: (dv.read_pos(), dv.enabled, dv.tripped),
                              lambda v, t, i=i: self._got(i, *v, t))
            return
        th, t = self._theta(), self.p.t
        for i in np.flatnonzero(which & (t >= self.quiet)):
            dv = self.p.drives[i]
            dv.poll(t)
            self._got(i, th[i] - dv.zero_at, dv.enabled, dv.tripped, t)

    def _got(self, i: int, r: float, enabled: bool, tripped: bool, t: float) -> None:
        q = r / self.N + self.c[i]
        if t > self.t_read[i]:
            self.qd[i] = (q - self.q[i]) / (t - self.t_read[i])
        self.t_read[i], self.q[i] = t, q
        self.enabled[i], self.tripped[i] = enabled, tripped
        if tripped and self.drives[i] != "tripped":
            self.drives[i] = "tripped"
            self._fail(f"leg {i}: stall trip (0x9D)")

    def _request(self, i: int, read, done) -> None:
        """Ask drive i: done(read(drive) as it answers, t the reply is in).
        Lumped: answered at once. One outstanding per drive (C2)."""
        dv, t = self.p.drives[i], self.p.t
        if not self.bus:
            done(read(dv), t)
            return
        if not np.isnan(self.asked[i]):
            return
        self.asked[i], ep = t, self.epoch[i]

        def answered(tr, v):
            self.asked[i] = np.nan
            if ep == self.epoch[i]:
                done(v, tr)

        def served(ts):
            v = read(dv)
            self.wire[i].send(ts, 8, lambda tr: answered(tr, v))
        self._tx(i, 2, lambda ta: dv.request(ta, served))

    def _fail(self, why: str) -> None:
        if self.state in ("fault", "clearing"):
            self.fault = f"{self.fault}; {why}"
            return
        self.state, self.fault = "fault", why
        self.target = self.N * (self.q - self.c)  # the others hold where they are
        self._f5_all()

    # ---- frames ----
    def _tx(self, i: int, nbytes: int, fn) -> None:
        """A frame to drive i: fn(t it arrives) — over its bus, or at once."""
        if self.bus:
            self.wire[i].send(self.p.t, nbytes, fn)
        else:
            fn(self.p.t)

    def _f5(self, i: int, x: float) -> None:
        dv = self.p.drives[i]
        self._tx(i, 8, lambda ta: dv.f5(ta, x, self.speed, self.acc))

    def _f5_all(self) -> None:
        for i in range(self.p.n):
            if self.drives[i] == "on":
                self._f5(i, float(self.target[i]))
        self.f5_t = self.p.t

    def _zero_here(self, i: int) -> None:
        """0x92 at drive i where it stands (lumped: a read now; else the last,
        ≤ 10 ms old: only done at rest): the origin follows the zero."""
        if not self.bus:
            self._read(np.arange(self.p.n) == i)
        self.c[i] = self.q[i]
        self.epoch[i] += 1
        dv = self.p.drives[i]
        self._tx(i, 2, dv.zero)
        self.quiet[i] = self.p.t + QUIET
        self.target[i] = 0.0

    # ---- boot (§6) ----
    def _configure(self) -> None:
        for i, dv in enumerate(self.p.drives):
            self._tx(i, 8, lambda ta, dv=dv: dv.configure(ta, STALL_ERR, STALL_TIME, SILENCE))

    def _boot(self) -> None:
        self._configure()
        for i in range(self.p.n):
            self._request(i, lambda dv: (dv.read_abs(), dv.read_pos()), lambda v, t, i=i: self._origin(i, *v, t))
        self.boot_sent = True

    def _origin(self, i: int, a: float, r: float, t: float) -> None:
        """0x35 → the motor angle mod 2π; the turn from the landing window; then 0x92 there."""
        cal = self.cal
        m = (a - cal.abs_home[i] + math.pi) % (2 * math.pi) - math.pi
        m += 2 * math.pi * round((self.N * cal.land[i] - m) / (2 * math.pi))
        self.c[i] = (m - r) / self.N  # the read r then meant crank m/N
        self._got(i, r, False, False, t)
        self._zero_here(i)
        self.booted.add(i)
        if len(self.booted) == self.p.n:
            self.state = "off"

    # ---- the PC's side ----
    def usb(self, q) -> None:
        """A frame from the host: six crank angles (rad)."""
        self.usb_t = self.p.t
        if self.state == "on":
            self.target = self.N * (np.asarray(q, float) - self.c)
            self._f5_all()

    def power(self, action: str) -> None:
        s, t, drives = self.state, self.p.t, self.p.drives
        if action == "enable" and s == "off":
            for i, dv in enumerate(drives):
                self._zero_here(i)
                self._tx(i, 3, lambda ta, dv=dv: dv.f3(ta, True))
                self._f5(i, 0.0)
                self.drives[i] = "on"
            self.state = "enabling"
            self.due.append((t + SETTLE, self._enabled))
        elif action == "enable" and s == "stopped":
            self.target = self.N * (self.q - self.c)  # resume where it stands
            self.state, self.fault, self.usb_t = "on", None, t
            self._f5_all()
        elif action == "release" and s in ("on", "stopped"):
            if np.abs(self.qd).max() > REST:
                raise ValueError("release: the platform is moving (stop first)")
            for i, dv in enumerate(drives):
                self._tx(i, 3, lambda ta, dv=dv: dv.f3(ta, False))
                self.drives[i] = "off"
            self.state = "off"
            self.due.append((t + SETTLE, self._released))
        elif action == "stop" and s in ("on", "enabling", "fault"):
            for i, dv in enumerate(drives):
                if self.drives[i] == "on":
                    self._tx(i, 2, dv.f7)
            self.state = "stopped" if s != "fault" else s
        elif action == "clear" and s == "fault":
            tripped = [i for i, d in enumerate(self.drives) if d == "tripped"]
            for i in tripped:
                self._tx(i, 2, drives[i].clear)
                self.drives[i] = "clearing"
            self.state = "clearing"
            self.due.append((t + CLEAR_WAIT, lambda: self._cleared(tripped)))
        else:
            raise ValueError(f"{action}: not while {s}" if action in ("enable", "release", "stop", "clear")
                             else f"power {action!r}: enable, release, stop or clear")

    def _enabled(self) -> None:
        if self.state != "enabling":
            return
        if self.enabled.all():
            self.state, self.usb_t = "on", self.p.t
        else:
            self._fail("enable: a drive did not take F3 1")

    def _released(self) -> None:
        held = np.flatnonzero(self.enabled).tolist()
        if held and self.state == "off":
            for i in held:
                self.drives[i] = "on"
            self.target = self.N * (self.q - self.c)
            self._fail(f"release: legs {held} refused F3 0 (still running)")

    def _cleared(self, which: list) -> None:
        if self.state != "clearing":
            return
        for i in which:
            if not self.enabled[i]:
                self._fail(f"leg {i}: did not re-enable after 0x3D")
                return
            self._zero_here(i)  # resync: Δ shifted by the lag it dropped (servo42d-model §5)
            self._f5(i, 0.0)
            self.drives[i] = "on"
        self.state, self.fault = "stopped", None

    # ---- one plant step ----
    def step(self) -> None:
        p = self.p
        for b in self.bus or ():
            b.step(p.t)
        if self.state == "booting" and not self.boot_sent:
            self._boot()
        late = np.flatnonzero(p.t - self.asked > NO_REPLY)
        if late.size:
            self.asked[late] = np.nan
            self._fail(f"legs {late.tolist()}: no reply in {NO_REPLY * 1e3:.0f} ms (C2)")
        while self.due and self.due[0][0] <= p.t:
            self.due.pop(0)[1]()
        if self.state == "on" and p.t - self.usb_t > USB_FAULT:
            self._fail(f"host silent for {USB_FAULT * 1e3:.0f} ms")
        if self.state in ("on", "fault") and p.t - self.f5_t >= TICK - 1e-9:
            self._f5_all()  # the heartbeat: the targets in force again (§5)
        p.step()
        due = p.s % self.slot[1] == self.slot[0]
        if due.any():
            self._read(due)
