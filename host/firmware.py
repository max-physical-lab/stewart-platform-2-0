"""The STM32G474's firmware over the six drives, as docs/hardware/controller-g474.md
§5–6 specify it: what host/machine.py SimMachine runs on the plant, and what
the real G474 will run on the CAN buses. It knows the drives only through
their frames (balance/drive.py: F5, F3, F7, 0x92, 0x3D, the 0x9D and 0x98
settings) and their reads (0x31 position, 0x35 single-turn angle, 0x3E/0x3A
flags, 0x00 a setting), each its own frame.

Crank angles (the host's, rad, 0 at pose 0) ↔ motor angles: per drive an
origin c (the crank angle where its 0x92 zero sits), so a read r means the
crank at r/N + c and a crank target q is the F5 target N·(q − c). The
origin comes from the calibration at boot (§6 step 3: 0x35 at the known
landing pose) and is carried over every 0x92 the firmware sends.

The power states and commands: host/fwpower.py; the reads: host/fwreads.py;
the boot: host/fwboot.py.
Event-driven: a plant step runs the firmware only when something is due
(a frame in: the buses' `next`; the timer, a timed step, a timeout, the
boot: `wake`; a read slot: `slot_s`), so the protocol costs nothing on the
steps between.
Frames: with clocked drives (balance/drive.py, the live machine) each goes
over its leg's bus (balance/can.py); a read is a request served on a drive
tick and answered over the bus (one outstanding per drive, 150 ms: C2), a
reply asked before a 0x92 or 0x3D dropped; MISSES unanswered in a row
fault (§6), and a drive given up on is left alone QUIET_GIVE_UP (C2). A
read slot asks one register (0x31 or a flag, host/fwreads.py). Lumped
drives (the validated models): frames act at once, reads are the truth
(a cold boot's chain of requests completes on its first step). Not
modeled: the replies to F3, 0x92 and F7 (3 bytes each, sent even with
`8C 00 00`: servo42d-model §1): neither on the wire nor outstanding (C2).
"""

from __future__ import annotations

import heapq
import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from balance.can import buses
from balance.canbank import BusBank
from balance.drive import REENABLE
from balance.servo import F5_RPM_MAX

from .fwboot import STEPS, Boot
from .fwpower import Power
from .fwreads import NO_REPLY, Reads
from .fwsend import PATTERN, QUANT, TICK, Send
USB_FAULT = 0.25  # s without a host frame while on
REST = 0.02  # rad/s of crank: at rest, for a release
SETTLE = 0.05  # s after an F3 before its effect is checked
QUIET = 2e-3  # s after a 0x92 before the drive is read again (its read coordinates move when served: C2)
MISSES = 3  # unanswered requests in a row that fault (§6)
QUIET_GIVE_UP = 3e-3  # s a drive is left alone after a request given up on (C2)
CLEAR_WAIT = REENABLE + 0.08  # s after 0x3D before the drive is enabled again (§6: wait ~1.4 s)
SLOTS_OFF = 2 ** 62  # a plant step never reached (balance/stepper.py BIG)
STATES = ("booting", "off", "enabling", "on", "stopped", "fault", "clearing")


@dataclass(frozen=True)
class Calibration:
    """What the firmware stores per drive: `abs_zero` the 0x35 angle (motor
    rad) at pose 0, `land` the crank angle (rad) the platform lands at,
    released. Good to within half a motor turn (2π/N of crank): §6 step 3."""
    abs_zero: np.ndarray
    land: np.ndarray


if TYPE_CHECKING:
    from balance.can import Bus
    from balance.canbank import BusView


class G474(Boot, Reads, Power, Send):
    REST, SETTLE, CLEAR_WAIT = REST, SETTLE, CLEAR_WAIT
    if TYPE_CHECKING:  # None on unclocked drives, which never send (the mixins' paths run over buses: Kernel's `bus`)
        bus: list[Bus] | list[BusView] | None

    def __init__(self, plant, cal: Calibration | None, speed: float, acc: int, read_hz: float, origin=None,
                 tim=(TICK, 0.0), delivery: str = "locked", shape=None, pattern: int = PATTERN, quant=QUANT,
                 f5n: int | None = None):
        """`cal` None: the drives are already on, zeroed at pose 0, their origin
        `origin` (crank rad; the encoder zero error's negative): a booted machine.
        Else a cold one: it knows nothing of the plant but `cal` (what the
        factory measured) until its boot reads the drives; no position
        (NaN) before then.
        `tim` (period, phase) s: the F5 timer on the G474's own clock (clocked drives);
        `delivery`, `shape`, `pattern`, `f5n`, `quant`: how the F5s go out (host/fwsend.py)."""
        if not 0 < speed <= F5_RPM_MAX or not 0 <= acc <= 255 or acc != int(acc):
            raise ValueError(f"F5 speed {speed} RPM (0–{F5_RPM_MAX}), acc {acc} (0–255): out of the frame's range")
        self.p, self.cal, self.speed, self.acc = plant, cal, speed, acc
        self.N, n = plant.ratio, plant.n
        clocked = all(dv.clock for dv in plant.drives)
        # between a drive's reads: F5 timer ticks over the buses (its TIM interrupt sends them, controller-g474.md
        # §5: `_sends`), plant steps lumped
        every = round(1 / (read_hz * (TICK if clocked else plant.m.opt.timestep)))
        self.slot = (np.arange(n) * every // n, every)  # drive i reads at k % every == slot_i (k: the tick, the step)
        self.slots = sorted(set(self.slot[0].tolist()))
        self.slot_s = SLOTS_OFF if clocked else self._next_slot(plant.s)  # lumped: the next plant step a read is due at
        self.drives = ["on" if cal is None else "off"] * n
        self.state, self.fault = ("on" if cal is None else "booting"), None
        self.due: list = []  # heap of (t, k, fn): the firmware's own timed steps
        self.k = 0  # timed steps scheduled: their order among equal times
        self.wake = -math.inf  # nothing to do on a step before this (the timer, a timed step, a timeout, …)
        bank = getattr(plant, "bank", None)  # drives as arrays: F5s on the wire as data its kernel delivers
        bb = BusBank(bank) if clocked and bank is not None else None
        self.bus = (buses() if bb is None else bb.views) if clocked else None
        self.banked = clocked and bank is not None
        self.wire = {leg: b for b in self.bus or () for leg in b.legs} if clocked else {}
        self._init_send(tim, delivery, shape, pattern, read_hz, quant, f5n)  # (the kernel's arrays: the views below are theirs)
        self.usb_t = plant.t  # (f5_t: host/fwsend.py)
        self.quiet[:] = -np.inf  # no read before this (a 0x92 in flight)
        self.FB[:] = False  # enabled, tripped as last read (0x3A, 0x3E), suspect: views (host/fwkernel.py)
        self.c[:] = 0.0 if origin is None else origin  # each drive's origin (crank rad)
        self.t_read[:], self.q[:] = np.nan, np.nan  # each drive's last read: none before its boot
        self.qd[:] = 0.0  # crank rad/s from the last two reads (a release waits for rest)
        self.kreads = self.banked and os.environ.get("SP2_KREADS", "1") != "0"  # reads as data (host/fwreads.py _kask)
        if bb is not None:
            bb.on_reply = self._replied
        self.target = np.zeros(n)  # motor F5 targets in force
        self.asked[:] = np.nan  # t a request went out, unanswered (C2; host/fwkernel.py's array)
        self.epoch[:] = 0  # 0x92s and 0x3Ds sent: a reply from before one is stale
        self.asks[:] = 0  # requests sent: a reply to one given up on is not the next one's
        self.misses[:] = 0  # unanswered requests in a row
        self.trip_only = self.relapse = self.braked = False  # the fault: stall trips only; clearing failed; F7 sent
        self.en_tries = 0  # F3 1 asked again so far this Enable (host/fwpower.py _enabled)
        self.clear_to = "stopped"  # where a clear ends: stopped (from a fault) or off
        self.booted, self.boot_sent = set(), False
        self.boot = np.zeros(n, int)  # each drive's boot step (host/fwboot.py STEPS)
        self.rewrites = np.zeros(n, int)  # its 0x9D writes given up on
        self.rot[:] = 0  # each drive's place in the read rotation (host/fwreads.py)
        self.want: list = [None] * n  # a register a check needs read next ("en", "trip")
        # suspect: read 0x3A = 0 while on, 0x3E asked to tell a trip (FB's)
        self.since = np.zeros(n, int)  # requests sent when a check began: a 0x3A asked later shows it
        self.k_en[:] = 0  # the request the last 0x3A answered
        if cal is None:  # booted before: configured, on, holding where it is (its reads go on from then)
            self.boot[:], self.booted = len(STEPS), set(range(n))
            self._learned()  # and each drive's tick (host/fwsend.py)
            self._read(np.ones(n, bool), truth=True)
            self.target = self.N * (self.q - self.c)

    # ---- frames ----
    def _zero_here(self, i: int, read: bool = True) -> None:
        """0x92 at drive i where it stands (lumped: a read now; else the last,
        ≤ 30 ms old: only done at rest): the origin follows the zero."""
        if read and not self.bus:
            self._read(np.arange(self.p.n) == i)
        self.c[i] = self.q[i]
        self.epoch[i] += 1
        dv = self.p.drives[i]
        self._tx(i, 2, dv.zero)
        self.quiet[i] = self.p.t + QUIET
        self.target[i] = 0.0

    # ---- timing ----
    def _at(self, t: float, fn) -> None:
        """fn() on the first step at or after t."""
        self.k += 1
        heapq.heappush(self.due, (t, self.k, fn))
        self.wake = min(self.wake, t)  # as _rewake would: callers need not

    def _next_slot(self, s: int) -> int:
        """The first plant step after s at which some drive's read is due."""
        every, k = self.slot[1], s % self.slot[1]
        return s - k + next((o for o in self.slots if o > k), every + self.slots[0])

    def _rewake(self) -> None:
        self.wake = self._next_wake()

    def _next_wake(self, send: float | None = None, amin: float | None = None) -> float:
        """The first time anything of the firmware's own can be due (wire
        arrivals are the buses'): the timer or the heartbeat (`send`: the sends' own, given), a timed
        step, a request given up on, a silent host, the boot's start."""
        p, w = self.p, math.inf
        if self.bus:
            w = self._send_wake() if send is None else send
        elif self.state == "on" or self.state == "fault" and not self.braked:
            w = self.f5_t + TICK - 1e-9
        if self.due:
            w = min(w, self.due[0][0])
        if self.state == "on":
            w = min(w, self.usb_t + USB_FAULT)
        if not math.isnan(a := self._amin() if amin is None else amin):
            w = min(w, a + NO_REPLY)
        if self.state == "booting" and not self.boot_sent:
            w = p.t
        return w

    # ---- one plant step ----
    def step(self) -> None:
        """One plant step; the firmware's work only on the steps something is due."""
        self.pre_step()
        self.p.step()
        self.post_step()

    def pre_step(self) -> None:
        """`step` before its plant step: what is due (host/runner.py runs the plant step itself)."""
        t = self.p.t
        if t >= self.wake or any(t >= b.next for b in self.bus or ()):
            self._events(t)

    def post_step(self) -> None:
        """`step` after its plant step: the reads due on the step reached."""
        p = self.p
        if p.s >= self.slot_s:
            self.slot_s = self._next_slot(p.s)
            self._slots()
            self._rewake()

    def idle_until(self) -> tuple[float, int, tuple | None]:
        """(t, s, fw): `step` does nothing but the plant step on a step before t (its wake, a frame
        due off a bus) that ends before step s (the next read slot). Banked buses (fw: the plant
        kernel's firmware limits, balance/stepper.py, and the slots' arrays): t leaves the wake and
        the buses to the kernel, which delivers the F5s due when nothing else is (as _events would),
        sends the slot frames of the buses `_kernel` marks (balance/f5slots.py) and rewakes;
        idled(wake). The wake is never past a slot's send time (each rewake's _send_wake): one
        that is the kernel's slots' is theirs, the kernel's wake the rest."""
        if not self.banked:
            return min([self.wake, *(b.next for b in self.bus or ())]), self.slot_s, None
        mine, send = self._kernel()
        rest0, amin = self._next_wake(send, math.nan), self._amin()  # rest0: but for the oldest request's term
        boot = self.state == "booting" and not self.boot_sent  # (_next_wake's last word: now)
        rest = rest0 if boot or math.isnan(amin) else min(rest0, amin + NO_REPLY)  # = _next_wake(send, amin)
        return math.inf, self.slot_s, (self.wake if self.wake < mine else rest, rest, amin, NO_REPLY,
                                       self.usb_t if self.state == "on" else math.nan, USB_FAULT,
                                       self._slot_args(), rest0, float(boot))

    def _slot_args(self) -> tuple:
        """The slots' arrays for the kernel (made once; again when the frame log is replaced: fwkernel.py log)."""
        sl = self.__dict__.get("_slotargs")
        if sl is None or sl[6] is not self.LG:
            sl = self._slotargs = (self.DF, self.DI, self.BI, self.PL, self.KF, self.WR, self.LG, *self.scratch,
                                   *self.tickbank.arrays, self.FB)
        return sl

    def _amin(self) -> float:
        """The oldest request still unanswered (nan: none); in Python (a call per batch of steps)."""
        return min((a for a in self.asked.tolist() if a == a), default=math.nan)

    def idled(self, wake: float) -> None:
        """The kernel's steps are over, its _events run (a delivery, a slot frame): the wake its
        _rewake gives, the kernel's sends with it."""
        self.wake = min(wake, self._send_wake())

    def _events(self, t: float) -> None:
        for b in self.bus or ():
            if t >= b.next:  # (a bus with nothing in by t: its step delivers nothing)
                b.step(t)
        if self.state == "booting" and not self.boot_sent:
            self._boot()
        late = [i for i, a in enumerate(self.asked.tolist()) if t - a > NO_REPLY]  # (floats: 6 of them)
        if late:  # given up on (C2): left alone a moment, asked again; MISSES in a row fault
            late = np.array(late)
            self.asked[late] = np.nan
            self.read_slot[late] = math.inf  # (its reply, if it comes yet, samples the tick only)
            self.reply_win[late] = math.inf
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
            if t >= self._send_wake():  # the F5 timer, each locked drive's slots (host/fwsend.py)
                self._sends(t)
        elif sending and t - self.f5_t >= TICK - 1e-9:
            self._f5_all()  # the heartbeat: the targets in force again (§5)
        self._rewake()

    def _slots(self) -> None:
        """The reads due on this F5 timer tick (lumped: plant step): its drives' slots."""
        p = self.p
        due = (self.tim_k if self.bus else p.s) % self.slot[1] == self.slot[0]
        if self.boot_sent and len(self.booted) < p.n:  # a drive with no origin reads nothing worth reporting
            for i in np.flatnonzero(due & (p.t >= self.quiet)).tolist():
                if i not in self.booted and self.state == "booting":  # its slot asks again one given up on
                    self._boot_retry(i)
            due &= np.isin(np.arange(p.n), list(self.booted))
        due &= ~(self.locked() | self.acquiring_by_partner())  # on its own tick: in its gaps; acquiring: its partner's
        if due.any():
            self._read(due)
