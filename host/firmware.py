"""The STM32G474's firmware over the six drives, as docs/hardware/controller-g474.md
§5–6 specify it: what host/machine.py SimMachine runs on the plant, and what
the real G474 will run on the CAN buses. It knows the drives only through
their frames (balance/drive.py: F5, F3, F7, 0x92, 0x3D, 0x9D/0x98 settings)
and their reads (0x31 position, 0x35 single-turn angle, 0x3E/0x3A flags).

Crank angles (the host's, rad, 0 at pose 0) ↔ motor angles: per drive an
origin c (the crank angle where its 0x92 zero sits), so a read r means the
crank at r/N + c and a crank target q is the F5 target N·(q − c). The
origin comes from the calibration at boot (§6 step 3: 0x35 at the known
landing pose) and is carried over every 0x92 the firmware sends.

The power states and commands: host/fwpower.py; the reads: host/fwreads.py.
Event-driven: a plant step runs the firmware only when something is due
(a frame in, the timer, a read slot, a timed step, a timeout: `wake`), so
the protocol costs nothing on the steps between.
Frames: with clocked drives (balance/drive.py, the live machine) each goes
over its leg's bus (balance/can.py); a read is a request served on a drive
tick and answered over the bus (one outstanding per drive, 150 ms: C2), a
reply asked before a 0x92 or 0x3D dropped; MISSES unanswered in a row
fault (§6), and a drive given up on is left alone QUIET_GIVE_UP (C2). The
flags (0x3A, 0x3E) come with each position read (ASSUMED: the real loop
rotates them with 0x31, §3). Lumped
drives (the validated models): frames act at once, reads are the truth.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np

from balance.can import buses
from balance.drive import REENABLE

from .fwpower import Power
from .fwreads import NO_REPLY, Reads

STALL_ERR, STALL_TIME = math.radians(23), 0.202  # 0x9D (servo42d-model §6)
SILENCE = 0.3026  # s, 0x98 (§6 step 2)
TICK = 1 / 800  # s, the F5 timer
USB_FAULT = 0.25  # s without a host frame while on
REST = 0.02  # rad/s of crank: at rest, for a release
SETTLE = 0.05  # s after an F3 before its effect is checked
QUIET = 2e-3  # s after a 0x92 before the drive is read again (its read coordinates move when served: C2)
MISSES = 3  # unanswered requests in a row that fault (§6)
QUIET_GIVE_UP = 3e-3  # s a drive is left alone after a request given up on (C2)
CLEAR_WAIT = REENABLE + 0.08  # s after 0x3D before the drive is enabled again (§6: wait ~1.4 s)
STATES = ("booting", "off", "enabling", "on", "stopped", "fault", "clearing")


@dataclass(frozen=True)
class Calibration:
    """What the firmware stores per drive: `abs_zero` the 0x35 angle (motor
    rad) at pose 0, `land` the crank angle (rad) the platform lands at,
    released. Good to within half a motor turn (2π/N of crank): §6 step 3."""
    abs_zero: np.ndarray
    land: np.ndarray


class G474(Reads, Power):
    REST, SETTLE, CLEAR_WAIT = REST, SETTLE, CLEAR_WAIT

    def __init__(self, plant, cal: Calibration | None, speed: float, acc: int, read_hz: float, origin=None,
                 tim=(TICK, 0.0)):
        """`cal` None: the drives are already on, zeroed at pose 0, their origin
        `origin` (crank rad; the encoder zero error's negative): a booted machine.
        `tim` (period, phase) s: the F5 timer on the G474's own clock (clocked drives)."""
        self.p, self.cal, self.speed, self.acc = plant, cal, speed, acc
        self.N, n = plant.ratio, plant.n
        self.c = np.zeros(n) if origin is None else np.array(origin, float)
        every = round(1 / (read_hz * plant.m.opt.timestep))  # plant steps between a drive's reads
        self.slot = (np.arange(n) * every // n, every)  # drive i reads at s % every == slot_i
        self.slots = sorted(set(self.slot[0].tolist()))
        self.slot_s = self._next_slot(plant.s)  # the next plant step a read is due at
        self.t_read, self.q = np.full(n, plant.t), np.zeros(n)
        self.qd = np.zeros(n)  # crank rad/s from the last two reads (a release waits for rest)
        self.target = np.zeros(n)  # motor F5 targets in force
        self.usb_t = self.f5_t = plant.t
        self.tim_period, self.tim_next = tim[0], plant.t + tim[1]
        self.drives = ["on" if cal is None else "off"] * n
        self.state, self.fault = ("on" if cal is None else "booting"), None
        self.due: list = []  # heap of (t, k, fn): the firmware's own timed steps
        self.k = 0  # timed steps scheduled: their order among equal times
        self.wake = -math.inf  # nothing to do on a step before this (the timer, a timed step, a timeout, …)
        self.quiet = np.full(n, -np.inf)  # lumped: no read before this (a 0x92 in flight)
        self.enabled, self.tripped = np.zeros(n, bool), np.zeros(n, bool)  # as last read (0x3A, 0x3E)
        clocked = all(dv.clock for dv in plant.drives)
        self.bus = buses() if clocked else None
        self.wire = {leg: b for b in self.bus for leg in b.legs} if clocked else {}
        self.asked = np.full(n, np.nan)  # t a request went out, unanswered (C2)
        self.epoch = np.zeros(n, int)  # 0x92s and 0x3Ds sent: a reply from before one is stale
        self.asks = np.zeros(n, int)  # requests sent: a reply to one given up on is not the next one's
        self.misses = np.zeros(n, int)  # unanswered requests in a row
        self.trip_only = self.relapse = self.braked = False  # the fault: stall trips only; clearing failed; F7 sent
        self.clear_to = "stopped"  # where a clear ends: stopped (from a fault) or off
        self.booted, self.boot_sent = set(), False
        self._read(np.ones(n, bool), truth=True)
        if cal is None:  # booted before: configured, on, holding where it is
            self._configure()
            self.target = self.N * (self.q - self.c)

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
        self.boot_sent = True

    def _ask_origin(self, i: int) -> None:
        """0x35 and 0x31 of a drive not booted yet: asked in its read slot until
        it answers (a give-up retries; MISSES in a row fault)."""
        self._request(i, lambda dv: (dv.read_abs(), dv.read_pos()), lambda v, t: self._origin(i, *v, t))

    def _origin(self, i: int, a: float, r: float, t: float) -> None:
        """0x35 → the motor angle mod 2π; the turn from the landing window; then 0x92 there."""
        cal = self.cal
        m = (a - cal.abs_zero[i] + math.pi) % (2 * math.pi) - math.pi
        m += 2 * math.pi * round((self.N * cal.land[i] - m) / (2 * math.pi))
        self.c[i] = (m - r) / self.N  # the read r then meant crank m/N
        self._got(i, r, False, False, t)
        self.qd[i] = 0.0  # the jump to the found origin is no motion
        self._zero_here(i)
        self.booted.add(i)
        if len(self.booted) == self.p.n and self.state == "booting":  # a fault meanwhile stays one
            self.state = "off"

    # ---- the PC's side ----
    def usb(self, q) -> None:
        """A frame from the host: six crank angles (rad). Over the buses the
        latest goes out on the next F5 timer tick (§5: USB and the timer are
        decoupled: 0–1.25 ms more, and the two clocks beat); lumped, at once."""
        self.usb_t = self.p.t
        if self.state == "on":
            self.target = self.N * (np.asarray(q, float) - self.c)
            if not self.bus:
                self._f5_all()

    # ---- timing ----
    def _at(self, t: float, fn) -> None:
        """fn() on the first step at or after t."""
        self.k += 1
        heapq.heappush(self.due, (t, self.k, fn))
        self.wake = min(self.wake, t)

    def _next_slot(self, s: int) -> int:
        """The first plant step after s at which some drive's read is due."""
        every, k = self.slot[1], s % self.slot[1]
        return s - k + next((o for o in self.slots if o > k), every + self.slots[0])

    def _rewake(self) -> None:
        """The first time anything of the firmware's own can be due (wire
        arrivals are the buses'): the timer or the heartbeat, a timed step,
        a request given up on, a silent host."""
        p, w = self.p, math.inf
        if self.bus:
            w = self.tim_next
        elif self.state == "on" or self.state == "fault" and not self.braked:
            w = self.f5_t + TICK - 1e-9
        if self.due:
            w = min(w, self.due[0][0])
        if self.state == "on":
            w = min(w, self.usb_t + USB_FAULT)
        if not np.isnan(self.asked).all():
            w = min(w, float(np.nanmin(self.asked)) + NO_REPLY)
        if self.state == "booting" and not self.boot_sent:
            w = p.t
        self.wake = w

    # ---- one plant step ----
    def step(self) -> None:
        """One plant step; the firmware's work only on the steps something is due."""
        p = self.p
        t = p.t
        if t >= self.wake or self.bus and (t >= self.bus[0].next or t >= self.bus[1].next or t >= self.bus[2].next):
            self._events(t)
        p.step()
        if p.s >= self.slot_s:
            self.slot_s = self._next_slot(p.s)
            self._slots()
            self._rewake()

    def _events(self, t: float) -> None:
        p = self.p
        for b in self.bus or ():
            b.step(t)
        if self.state == "booting" and not self.boot_sent:
            self._boot()
        late = np.flatnonzero(t - self.asked > NO_REPLY)
        if late.size:  # given up on (C2): left alone a moment, asked again; MISSES in a row fault
            self.asked[late] = np.nan
            self.quiet[late] = np.maximum(self.quiet[late], t + QUIET_GIVE_UP)
            self.asks[late] += 1
            self.misses[late] += 1
            if (out := late[self.misses[late] >= MISSES]).size:
                self.misses[out] = 0
                self._fail(f"legs {out.tolist()}: no reply {MISSES}× {NO_REPLY * 1e3:.0f} ms (§6)")
        while self.due and self.due[0][0] <= t:
            heapq.heappop(self.due)[2]()
        if self.state == "on" and t - self.usb_t > USB_FAULT:
            self._fail(f"host silent for {USB_FAULT * 1e3:.0f} ms", hold_target=True)
        sending = self.state == "on" or self.state == "fault" and not self.braked
        if self.bus:
            if t >= self.tim_next:  # the F5 timer: the latest targets, every tick (§5)
                self.tim_next += self.tim_period
                if sending:
                    self._f5_all()
        elif sending and t - self.f5_t >= TICK - 1e-9:
            self._f5_all()  # the heartbeat: the targets in force again (§5)
        self._rewake()

    def _slots(self) -> None:
        """The reads due on this step (its drives' slots)."""
        p = self.p
        due = p.s % self.slot[1] == self.slot[0]
        if self.boot_sent and len(self.booted) < p.n:  # a drive with no origin reads nothing worth reporting
            for i in np.flatnonzero(due & (p.t >= self.quiet)):
                if i not in self.booted and self.state == "booting":  # its slot asks the origin until it answers
                    self._ask_origin(i)
            due &= np.isin(np.arange(p.n), list(self.booted))
        if due.any():
            self._read(due)
