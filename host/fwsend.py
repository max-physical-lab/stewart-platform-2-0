"""How the G474 delivers the host's crank angles as F5 frames
(docs/hardware/g474-delivery.md): a mixin of host/firmware.py G474 (its
fields: p, bus, wire, N, c, state, …). Three deliveries, `delivery`:

  timer    the F5 timer (TICK) sends each drive the latest host frame (the
           design before 2026-10-19: a frame can be overwritten, the next held
           two ticks, and the timer beats with every drive's tick)
  playout  the timer sends the host's trajectory (host/fwplay.py Playout)
           at the time the frame will act, LAG behind it
  locked   each drive on its own tick (host/fwplay.py Tick, from the replies
           to its reads): F5 on the first `f5n` of every `pattern` ticks, each
           aimed to arrive AIM of a period before the tick that serves it,
           with the trajectory at the middle of the hold it starts (until
           the next F5 serves), LAG behind; the other ticks of the pattern
           (the gaps) take a read (every `read_gaps`-th: READ_HZ; the drives of
           a bus STAGGER apart) or nothing; the drives of a bus start their
           patterns at the places that spread their F5s (`_start_k`). Each
           bus's frames go earliest tick first, none across the window a gap
           read's reply is due in (its sample), none late (skipped: the hold
           before it runs a tick longer). A drive not locked (its reads not
           in yet, stale) goes on the timer as in playout, the timer's frames
           on its bus held while its read is out (ACQUIRE: its reply then
           gives its tick; a 10 ms read on the 1.25 ms timer would meet the
           same frames every time).

`shape` (gain, floor RPM) sets each frame's speed field to gain × the
frame's motor speed + floor (none: `speed`): with acc = 0 the drive's
velocity command is clipped at it (servo42d-model §2).
Lumped drives (no buses): every host frame at once, as before.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, TypeVar

import numpy as np

from balance.can import frame_time
from balance import f5slots as S
from balance import fwread
from balance.canbank import F5Frame
from balance.drive import REPLY_PROC, TICK as DRIVE_TICK
from balance.servo import RPM

from .fwkernel import Kernel
from .fwplay import REPLY_C, Playout, TickBank
from .fwslots import AIM, F5_TX, Slots

_T = TypeVar("_T", float, np.ndarray)

TICK = 1 / 800  # s, the F5 timer (G474 clock)
DELIVERIES = ("timer", "playout", "locked")
QUANTS = (None, "round", "shape")  # the F5 target as sent: floats (the sim's old), whole counts, counts noise-shaped
QUANT = "round"  # the G474's (spec §4.3, B9; the delivery study that measured it was removed in 92f2ebd1): the same as floats but creep (+12 % ripple);
#   shaped toggles a count at a held target (257 Hz, audible)
PATTERN = 3  # drive ticks per pattern (default): the bench's 2 buses x 3 drives (g474-delivery §0)
UNLOCKED_EVERY = 3  # a drive not locked to its tick gets the F5 timer's frame only every this many ticks, staggered by leg: 800 Hz of F5 off the drive's tick hung the bench's drives (until a 24 V cycle); 267 Hz holds (firmware/g474/core/fw_cfg.h)
F5N = 1  # of them with an F5 (the first F5N), the rest gaps
LAG = 2.5e-3  # s from the host time of a target to the middle of the hold it acts in (G474 clock)
ASK_TX = frame_time(2)
QUEUE = 2  # drive ticks a request can wait: right behind an F5 it is served the tick after it (one frame per tick, servo42d-model §1; bench 2026-11-25: 1.1-2.2 ms)
ACQUIRE = ASK_TX + QUEUE * DRIVE_TICK * 1.01 + REPLY_C + F5_TX + 50e-6  # s from a request to its reply's end at the latest
WIRES = 12  # frames of a bus remembered (their spans: how long a reply waited)
HOLD_TIMER = TICK / 2  # s: a timer frame's hold, halved (its middle after the serve)


class Send(Slots, Kernel):
    if TYPE_CHECKING:  # (Kernel's narrower `bus`: the sends are called with buses, host/firmware.py)
        def _slots(self) -> None: ...  # host/firmware.py G474

    def _init_send(self, tim: tuple, delivery: str, shape, pattern: int, read_hz: float, quant=QUANT, f5n: int | None = None) -> None:
        if delivery not in DELIVERIES:
            raise ValueError(f"delivery {delivery!r}: one of {DELIVERIES}")
        if quant not in QUANTS:
            raise ValueError(f"quant {quant!r}: one of {QUANTS}")
        f5n = (F5N if pattern == PATTERN else pattern - 1) if f5n is None else f5n  # (a pattern of another length: one gap)
        if not 1 <= f5n < pattern:
            raise ValueError(f"f5n {f5n} of pattern {pattern}: at least one F5 and one gap per pattern")
        n = self.p.n
        self.delivery, self.shape, self.pattern, self.f5n = delivery, shape, pattern, f5n
        self.read_gaps = max(1, round((pattern - f5n) / (read_hz * pattern * DRIVE_TICK)))  # gaps per read
        self.g = TICK / tim[0]  # G474 s per plant s (its crystal)
        # the kernel's arrays (host/fwkernel.py), viewed as: slot_t G474 s, a locked drive's next slot
        # tick (inf: on the timer); slot_k its place in the pattern; send_at plant s its frame goes out;
        # reply_win plant s, when a gap read's reply is due on the wire; gaps since its last read;
        # read_at G474 s, the gap tick of its last gap read; skips (below); asked (host/firmware.py);
        # each bus's last WIRES frames (start, end): _span; the F5 timer's next tick (tim_next)
        self._init_kernel(WIRES, LAG, tim[0])
        self.quant = quant  # the F5 targets in whole absAxis counts (balance/f5slots.py quant): None, round, shape
        self.KF[S.F5Q], self.KF[S.F5SHAPE] = (S.ABS_AXIS / (2 * math.pi) if quant else 0.0), float(quant == "shape")
        self.tim_period, self.tim_next = tim[0], self.p.t + tim[1]
        self.f5_t = self.p.t
        self.play = Playout(self.PL)
        self.fitv[:] = -1  # no fit copied yet (fwkernel.py _elig)
        self.tickbank = TickBank(n, DRIVE_TICK * self.g)  # each drive's tick, G474 clock (balance/tickfit.py)
        self.ticks = self.tickbank.views
        self.read_slot[:] = math.inf  # G474 s: the gap tick a read was asked for
        self.acq_t = np.full(n, -math.inf)  # plant s of its last read in its partner's gap (acquiring)
        self.acq_hold = np.zeros(n, bool)  # its timer F5s held: a read in its partner's gap comes
        self.read_hz = read_hz
        self.held: dict = {b: [] for b in self.bus or ()}  # each bus's timer frames held for a reply (drives)
        self.slips[:] = 0  # gap reads served a tick or more past their gap
        # skips: slot frames skipped (they would have come late)

    def _learned(self) -> None:
        """A machine booted before: each drive's tick as its replies showed it then (off by
        what REPLY_C is off by)."""
        t = self.p.t
        for i, dv in enumerate(self.p.drives):
            if self.bus and dv.clock:
                period, phase = dv.clock
                tick = phase + math.ceil((t - phase) / period) * period
                self.ticks[i].known(self._local(tick + REPLY_PROC) - REPLY_C, period * self.g, self._local(t))

    @property
    def target(self) -> np.ndarray:
        return self._target

    @target.setter
    def target(self, x) -> None:
        """Targets set by the firmware itself (hold, enable, resume): the stream starts again."""
        self._target[:] = x
        self.play.reset()

    def _local(self, t: _T) -> _T:
        return t * self.g

    # ---- frames ----
    def _tx(self, i: int, nbytes: int, fn) -> None:
        """A frame to drive i: fn(t it arrives) — over its bus, or at once."""
        if len(self.LG):
            self._logs(i, nbytes, fn)
        if self.bus:
            end = self.wire[i].send(self.p.t, nbytes, fn)
            self._span(self.bus_k[i], end - frame_time(nbytes), end)
        else:
            fn(self.p.t)

    def _f5(self, i: int, x: float, speed: float | None = None) -> None:
        dv, x = self.p.drives[i], S.quant(self.DF, self.KF, i, float(x))
        self._tx(i, 8, F5Frame(i, dv, x, self.speed if speed is None else speed, self.acc))
        self.f5_t = self.p.t  # the last F5 out (lumped: the heartbeat counts from it)

    def _f5_all(self) -> None:
        for i in range(self.p.n):
            if self.drives[i] == "on":
                self._f5(i, float(self.target[i]))
        self.f5_t = self.p.t

    def _stream(self, i: int, mid: float) -> None:
        """An F5 to drive i whose hold is centred at `mid` (G474 s): the trajectory
        LAG before it while on and streaming, else the target in force."""
        if self.state != "on" or not self.play or self.delivery == "timer":
            self._f5(i, float(self.target[i]))
            return
        q, qd = self.play.at(mid - LAG)
        speed = None
        if self.shape:
            gain, floor = self.shape
            speed = min(self.speed, math.ceil(gain * self.N * abs(qd[i]) / RPM + floor))
        self._f5(i, float(self.N * (q[i] - self.c[i])), speed)

    # ---- the PC's side ----
    def usb(self, q, tag: float | None = None) -> None:
        """A frame from the host: six crank angles (rad) for host time `tag`
        (s). Over the buses it goes out on the next slot or F5 timer tick (§5:
        USB and the sends are decoupled), played out at its time; untagged,
        as it is (the stream starts again); lumped, at once."""
        self.usb_t = self.p.t
        if self.state == "on":
            x = self.N * (np.asarray(q, float) - self.c)
            if tag is None:
                self.target = x
            else:
                self._target[:] = x
                if self.bus:
                    self.play.put(self._local(self.p.t), tag, q)
            if not self.bus:
                self._f5_all()

    # ---- the replies: each drive's tick ----
    def _reply(self, i: int, tr: float, nbytes: int, current: bool = True) -> None:
        """A read's reply from drive i in at tr (plant s), n bytes: its first bit gives the drive's
        tick, unless it waited for the bus (it began where another frame ended: an interval).
        Not `current` (given up on, a newer request out): its tick only, not that request's slot."""
        fwread.tick_reply(i, float(tr), frame_time(nbytes), bool(current), self.DF, self.DI, self.BI, self.KF, self.WR,
                          *self.tickbank.arrays)  # the kernel's own (balance/fwread.py: one implementation)

    def _expect_reply(self, i: int, tau: float) -> None:
        """Drive i's read for its gap at tau (G474 s) is out: its reply due on the wire from then."""
        self.read_slot[i] = tau
        r0 = (tau + REPLY_C) / self.g
        self.reply_win[i] = r0, r0 + F5_TX

    # ---- the sends ----
    def _send_wake(self) -> float:
        """Plant s: the first send due (the timer, a locked drive's slot, timer frames held)."""
        w = min(self.tim_next, float(self.send_at.min()))
        for b in self.bus:
            if self.held[b] and (a := self._acquiring(b)) < math.inf:
                w = min(w, a)
        return w

    def _acquiring(self, b) -> float:
        """Plant s until which a read of a drive on bus b not locked yet is out (its reply, its
        tick, unknown: the timer's frames wait for it, or a reply that waited says nothing);
        -inf: none."""
        if self.delivery != "locked":
            return -math.inf
        legs: tuple[int, ...] = b.legs
        if any(self.acq_hold[j] for j in legs):
            return math.inf  # till the read goes (then till its reply)
        return max((self.asked[j] + ACQUIRE for j in legs
                    if not math.isfinite(self.slot_t[j]) and not math.isnan(self.asked[j])), default=-math.inf)

    def _sends(self, t: float) -> None:
        """The sends due at t (plant s): on the F5 timer the drives not locked (and which are:
        `_lock`), then each bus's slot frames due (`_dispatch`)."""
        sending = self.state == "on" or self.state == "fault" and not self.braked
        if not sending:  # an E-stop's F7 stands at once: no slot frame after it
            self.slot_t[:] = self.send_at[:] = math.inf
            self.acq_hold[:] = False
        if t >= self.tim_next:
            self.tim_next += self.tim_period
            self.tim_k += 1
            if sending:
                self._lock(t)
            self._slots()  # the reads its tick sends (host/firmware.py)
        for b in self.bus:
            held = self.held[b]
            if held and (not sending or t >= self._acquiring(b)):
                self.held[b] = []
                for i in held if sending else ():
                    if self.drives[i] == "on" and not math.isfinite(self.slot_t[i]):
                        self._stream(i, self._local(t) + (F5_TX + DRIVE_TICK / 2) * self.g + HOLD_TIMER)
            if any(self.send_at[j] <= t for j in b.legs):
                self._dispatch(b, t)

    def _start_k(self, i: int) -> int:
        """The place in the pattern drive i starts at (its slot_t set): of a pattern with F5s on at most
        half its ticks, the one that puts its F5s farthest (round the pattern's length) from those of the
        drives of its bus already locked; else 0."""
        pat, f5n = self.pattern, self.f5n
        if 2 * f5n > pat:
            return 0
        P = self.ticks[i].period
        w = pat * P
        mates = [(self.slot_t[j], self.slot_k[j], self.ticks[j].period) for j in self.wire[i].legs
                 if j != i and math.isfinite(self.slot_t[j])]
        best, best_k = -1.0, 0
        for k in range(pat):
            far = math.inf
            for m in range(f5n):
                a = self.slot_t[i] + ((m - k) % pat) * P
                for tj, kj, Pj in mates:
                    for mj in range(f5n):
                        d = math.fmod(abs(a - (tj + ((mj - kj) % pat) * Pj)), w)
                        far = min(far, min(d, w - d))
            if far > best:
                best, best_k = far, k
        return best_k

    def _lock(self, t: float) -> None:
        """The F5 timer's tick (sending): each drive on its own tick if that is known and fresh
        (from the first slot it can still make), else it gets this tick's F5."""
        local = self._local(t)
        for i in range(self.p.n):
            tk = self.ticks[i]
            if self.drives[i] != "on" or self.delivery != "locked" or not tk.fresh(local):
                if math.isfinite(self.slot_t[i]):
                    self._unhold(i)
                self.slot_t[i] = self.send_at[i] = math.inf
            elif not math.isfinite(self.slot_t[i]):
                self.slot_t[i] = tk.time(tk.index(local + AIM * tk.period + (F5_TX + DRIVE_TICK) * self.g))  # tk.period: G474 s
                self.slot_k[i] = self._start_k(i)
                self.send_at[i] = self._send_time(i)
            if not math.isfinite(self.slot_t[i]) and self.drives[i] == "on":
                b = self.wire[i]
                if t < self._acquiring(b):  # a reply that gives a tick is due: after it
                    if i not in self.held[b]:
                        self.held[b].append(i)
                elif self.delivery != "locked" or self.tim_k % UNLOCKED_EVERY == i % UNLOCKED_EVERY:
                    self._stream(i, local + (F5_TX + DRIVE_TICK / 2) * self.g + HOLD_TIMER)
