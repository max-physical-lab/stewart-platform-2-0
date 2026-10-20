"""The locked delivery's state as the arrays the plant kernel sends its slot
frames from (balance/f5slots.py): a mixin of host/fwsend.py Send. The
Python (host/fwslots.py) reads and writes the same arrays through views
(`slot_t`, `send_at`, `reply_win`, `slot_k`, `skips`, `gaps`, `read_at`,
`asked`; `tim_next`, `f5_t`), each bus's last frames are a ring (`_span`,
`_spans`), the playout writes its frames through (host/fwplay.py Playout),
and `_kernel` hands the kernel the buses whose two drives are locked and on
with nothing held (each the Python's own slots then: _acquire and _unhold do
nothing), and with all of them the timer, before each batch of plant steps.

Measured (oscar, the live machine, locked): a locked drive's slot each
~1 ms took the plant out of its kernel and back (~8 µs) and through the
firmware's Python (~25 µs), 5.5 times a host tick: 583 µs a tick against
the timer's 348.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from balance import f5slots as S
from balance.servo import RPM, f5_slew

from . import fwslots as SL
from .fwbase import FwBase
from balance import fwread

from .fwplay import HOLD, QUAD, REPLY_C, RISE, STALE

VIEWS = ("slot_t", "send_at", "reply_win", "slot_k", "skips", "gaps", "read_at", "asked", "read_slot", "q", "qd",
         "t_read", "c", "asks", "epoch", "misses", "slips", "fitv", "_target", "rot", "quiet", "enabled",
         "tripped", "suspect", "k_en")


if TYPE_CHECKING:
    from balance.bank import DriveBank
    from balance.can import Bus
    from balance.canbank import BusView
    from balance.plant import Plant

    class _BankedPlant(Plant):
        bank: DriveBank  # the kernel runs only on the banked plant (Kernel.banked)


class Kernel(FwBase):
    if TYPE_CHECKING:  # what the kernel's paths run with (streaming: over buses; banked), narrower than FwBase's
        p: _BankedPlant
        bus: list[Bus] | list[BusView]

    def _init_kernel(self, wires: int, lag: float, period: float) -> None:
        n, nb = self.p.n, len(self.bus or ())
        self.DF = np.full((n, S.NDF), math.inf)
        self.DF[:, S.READ_AT], self.DF[:, S.ASKED], self.DF[:, S.LAST] = -math.inf, math.nan, -math.inf
        self.DF[:, S.F5RES] = 0.0  # no rounding residual yet (balance/f5slots.py quant)
        self.DI = np.zeros((n, S.NDI), np.int64)
        self.BI = np.zeros((nb, S.W_LEN + 1), np.int64)
        for k, b in enumerate(self.bus or ()):
            self.BI[k, S.LEG0], self.BI[k, S.LEG1] = b.legs
            self.BI[k, S.BANK] = getattr(b, "b", k)
        self.bus_k = {leg: k for k, b in enumerate(self.bus or ()) for leg in b.legs}
        self.WR = np.zeros((nb, wires, 2))
        self.PL = np.zeros(S.T0 + 3 + 3 * n)
        self.KF = KF = np.zeros(S.NKF)
        # host/fwslots.py's constants as it reads them (its module's, now: a test may set them)
        KF[S.G], KF[S.PATTERN], KF[S.AIM], KF[S.LATE_GUARD] = self.g, self.pattern, SL.AIM, SL.LATE_GUARD
        KF[S.REPLY_GUARD], KF[S.F5_TX], KF[S.ASK_TX], KF[S.LAG] = SL.REPLY_GUARD, SL.F5_TX, SL.ASK_TX, lag
        KF[S.QUAD], KF[S.HOLD], KF[S.RATIO], KF[S.READ_GAPS] = QUAD, HOLD, self.N, self.read_gaps
        KF[S.STAGGER], KF[S.TIM_PERIOD], KF[S.STALE], KF[S.RISE] = SL.STAGGER, period, STALE, RISE
        KF[S.REPLY_C] = REPLY_C
        self.DI[:, S.WANT] = -1
        self.LG = np.zeros((0, 5))
        self.FB = np.zeros((n, 3), bool)  # the flags as last read (balance/fwread.py flag)
        self.scratch = (np.empty_like(self.DF), np.empty_like(self.DI), np.empty((nb, 3)))  # `ready`'s copies (bs: nb × 3)
        self._tstep = np.array([self.p.m.opt.timestep])  # the plant step (its sub-steps restore it)
        self._views()

    def _views(self) -> None:
        DF, DI = self.DF, self.DI
        self.slot_t, self.send_at, self.reply_win = DF[:, S.SLOT_T], DF[:, S.SEND_AT], DF[:, S.RW0:S.RW1 + 1]
        self.read_at, self.asked = DF[:, S.READ_AT], DF[:, S.ASKED]
        self.slot_k, self.skips, self.gaps = DI[:, S.SLOT_K], DI[:, S.SKIPS], DI[:, S.GAPS]
        # the reads' (host/fwreads.py; the kernel answers them too: balance/fwread.py)
        self.read_slot, self.q, self.qd, self.t_read, self.c = (DF[:, j] for j in (S.READ_SLOT, S.Q, S.QD, S.T_READ, S.C))
        self.asks, self.epoch, self.misses, self.slips, self.fitv = (DI[:, j] for j in (S.ASKS, S.EPOCH, S.MISSES,
                                                                                         S.SLIPS, S.FITV))
        self._target = DF[:, S.TARGET]  # the F5 targets in force (host/fwsend.py target; the USB link's: balance/usblink.py)
        self.rot, self.quiet, self.k_en = DI[:, S.ROT], DF[:, S.QUIET], DI[:, S.K_EN]  # (host/firmware.py)
        self.enabled, self.tripped, self.suspect = (self.FB[:, j] for j in (S.F_EN, S.F_TRIP, S.F_SUSPECT))

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k not in VIEWS}  # views pickle as copies: made again

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._views()

    @property
    def f5_t(self) -> float:
        return float(self.KF[S.F5T])

    @f5_t.setter
    def f5_t(self, t: float) -> None:
        self.KF[S.F5T] = t

    @property
    def usb_t(self) -> float:
        """Plant s of the host's last frame in (the kernel's USB link writes it: balance/usblink.py)."""
        return float(self.KF[S.USB_T])

    @usb_t.setter
    def usb_t(self, t: float) -> None:
        self.KF[S.USB_T] = t

    @property
    def tim_k(self) -> int:
        """F5 timer ticks so far (the read slots count them)."""
        return int(self.KF[S.TIM_K])

    @tim_k.setter
    def tim_k(self, k: int) -> None:
        self.KF[S.TIM_K] = k

    @property
    def tim_next(self) -> float:
        return float(self.KF[S.TIM_NEXT])

    @tim_next.setter
    def tim_next(self, t: float) -> None:
        self.KF[S.TIM_NEXT] = t

    # ---- each bus's last frames: (start, end), the oldest dropped ----
    def _span(self, k: int, a: float, e: float) -> None:
        BI, W = self.BI, self.WR
        h, m, w = int(BI[k, S.W_HEAD]), int(BI[k, S.W_LEN]), W.shape[1]
        if m == w:
            h, m = (h + 1) % w, m - 1
            BI[k, S.W_HEAD] = h
        W[k, (h + m) % w] = a, e
        BI[k, S.W_LEN] = m + 1

    def _spans(self, k: int) -> list:
        h, m, w = int(self.BI[k, S.W_HEAD]), int(self.BI[k, S.W_LEN]), self.WR.shape[1]
        return self.WR[k, (h + np.arange(m)) % w].tolist()

    # ---- the frame log (tests/test_fwsend_pin.py) ----
    def log(self, rows: int) -> None:
        """Keep every frame sent from now: (drive, plant s, bytes, F5 target, F5 speed field: NaN else)."""
        self.LG, self.KF[S.NLOG] = np.full((rows, 5), np.nan), 0

    def logged(self) -> np.ndarray:
        if (n := int(self.KF[S.NLOG])) > len(self.LG):
            raise RuntimeError(f"{n} frames sent, {len(self.LG)} kept: log more rows")
        return self.LG[:n]

    def _logs(self, i: int, nbytes: int, fn) -> None:
        n = int(self.KF[S.NLOG])
        if n < len(self.LG):
            self.LG[n, :3] = i, self.p.t, nbytes
            if (x := getattr(fn, "x", None)) is not None:
                self.LG[n, 3:] = x, fn.speed
        self.KF[S.NLOG] = n + 1

    # ---- the kernel's buses ----
    def _streaming(self) -> bool:
        return self.delivery == "locked" and self.state == "on" and bool(self.play) and not self.shape

    def _elig(self, k: int, b, st: list | None = None, hold: list | None = None) -> bool:
        """Bus b (k-th) is the kernel's (both drives locked and on, nothing held): its rows brought up to date.
        (st, hold: slot_t, acq_hold as lists, `_kernel`'s for all its buses: numpy's scalar reads cost.)"""
        l0, l1 = b.legs
        drives = self.drives
        sl: list = self.slot_t.tolist() if st is None else st
        hl: list = self.acq_hold.tolist() if hold is None else hold
        e = (drives[l0] == "on" and drives[l1] == "on" and sl[l0] < math.inf and sl[l1] < math.inf
             and not hl[l0] and not hl[l1] and not self.held[b])
        self.BI[k, S.ELIG] = e
        if e:
            DF, DI, seen, kreads, pd = self.DF, self.DI, self.fitv, self.kreads, self.p.drives
            for j in b.legs:
                dv, w = pd[j], self.want[j]  # a gap's read as the kernel asks it (balance/f5ask.py)
                DI[j, S.WANT] = -1 if w is None else fwread.REGS.index(w)
                DI[j, S.KASK] = kreads and dv.clock is not None and "request" not in vars(dv)
                tk = self.ticks[j]
                if seen[j] != tk.v:  # its fit moved since copied (host/fwplay.py Tick.v; the kernel only reads them)
                    seen[j] = tk.v
                    DF[j, S.PHASE], DF[j, S.PERIOD] = tk.phase, tk.period
                    DF[j, S.LAST] = tk.last if tk.locked else -math.inf
                DF[j, S.ORIGIN] = self.c[j]
        return e

    def _consts(self) -> None:
        KF = self.KF
        KF[S.SPEED], KF[S.FIELD] = self.speed * RPM, self.speed
        KF[S.SLEW] = f5_slew(self.acc) * self.p.bank.slew_scale

    def _kernel(self) -> tuple[float, float]:
        """Mark the buses the kernel sends the slot frames of (`_elig`; all of them: the timer too,
        ALL): -> (the first of the kernel's sends, the first send due otherwise: `_send_wake`
        without them)."""
        KF, send_at = self.KF, self.send_at
        KF[S.ON], KF[S.ALL] = self._streaming(), 0
        if not KF[S.ON]:
            return math.inf, self._send_wake()
        mine, w, every = math.inf, math.inf, len(self.booted) == self.p.n
        st, hold, sa = self.slot_t.tolist(), self.acq_hold.tolist(), send_at.tolist()
        for k, b in enumerate(self.bus):
            l0, l1 = b.legs
            if self._elig(k, b, st, hold):
                mine = min(mine, sa[l0], sa[l1])
            else:
                every = False
                w = min(w, sa[l0], sa[l1])
                if self.held[b] and (a := self._acquiring(b)) < math.inf:
                    w = min(w, a)
        if mine == math.inf:
            KF[S.ON] = 0
            return math.inf, self._send_wake()
        self._consts()
        if every:
            KF[S.ALL] = 1
            return min(mine, self.tim_next), w
        return mine, min(w, self.tim_next)

    def _sent_by_kernel(self, b, t: float) -> bool:
        """Bus b's slot frames due by t (an _events step's) sent by the kernel's own dispatch
        (balance/f5slots.py send_bus) if b is its now and none of them is a gap's read: -> sent."""
        if not self.banked or not self._streaming() or not self._elig(k := self.bus_k[b.legs[0]], b):
            return False
        self._consts()
        w = self.p.bank.wires
        return S.send_bus(t, self._tstep, self.DF, self.DI, self.BI, self.PL, self.KF, self.WR, self.LG,
                          *self.scratch, w.f, w.k, w.i, w.s, k)
