"""The locked delivery's state as the arrays the plant kernel sends its slot
frames from (balance/f5slots.py): a mixin of host/fwsend.py Send. The
Python (host/fwslots.py) reads and writes the same arrays through views
(`slot_t`, `send_at`, `reply_win`, `slot_k`, `skips`), each bus's last frames
are a ring (`_span`, `_spans`), the playout writes its frames through
(host/fwplay.py Playout), and `_kernel` hands the kernel the buses whose two
drives are locked and on with nothing held (each the Python's own slots
then: _acquire and _unhold do nothing) before each batch of plant steps.

Measured (oscar, the live machine, locked): a locked drive's slot each
~1 ms took the plant out of its kernel and back (~8 µs) and through the
firmware's Python (~25 µs), 5.5 times a host tick: 583 µs a tick against
the timer's 348.
"""

from __future__ import annotations

import math

import numpy as np

from balance.f5slots import (ASK_TX as K_ASK, BANK, ELIG, F5_TX as K_F5, FIELD, HOLD as K_HOLD, LAG as K_LAG, LEG0,
                             LEG1, NLOG, ON, ORIGIN, PERIOD, PHASE, QUAD as K_QUAD, RATIO, RW0, RW1, SEND_AT, SKIPS,
                             SLEW, SLOT_K, SLOT_T, SPEED, T0, W_HEAD, W_LEN, AIM as K_AIM, F5T, G, LATE_GUARD as K_LATE,
                             PATTERN as K_PATTERN, REPLY_GUARD as K_GUARD)
from balance.servo import RPM, f5_slew

from .fwplay import HOLD, QUAD
from .fwslots import AIM, ASK_TX, F5_TX, LATE_GUARD, REPLY_GUARD

VIEWS = ("slot_t", "send_at", "reply_win", "slot_k", "skips")


class Kernel:
    def _init_kernel(self, wires: int, lag: float) -> None:
        n, nb = self.p.n, len(self.bus or ())
        self.DF = np.full((n, ORIGIN + 1), math.inf)
        self.DI = np.zeros((n, SKIPS + 1), np.int64)
        self.BI = np.zeros((nb, W_LEN + 1), np.int64)
        for k, b in enumerate(self.bus or ()):
            self.BI[k, LEG0], self.BI[k, LEG1] = b.legs
            self.BI[k, BANK] = getattr(b, "b", k)
        self.bus_k = {leg: k for k, b in enumerate(self.bus or ()) for leg in b.legs}
        self.WR = np.zeros((nb, wires, 2))
        self.PL = np.zeros(T0 + 3 + 3 * n)
        self.KF = np.zeros(FIELD + 1)
        KF = self.KF
        KF[G], KF[K_PATTERN], KF[K_AIM], KF[K_LATE], KF[K_GUARD] = self.g, self.pattern, AIM, LATE_GUARD, REPLY_GUARD
        KF[K_F5], KF[K_ASK], KF[K_LAG], KF[K_QUAD], KF[K_HOLD], KF[RATIO] = F5_TX, ASK_TX, lag, QUAD, HOLD, self.N
        self.LG = np.zeros((0, 5))
        self._views()

    def _views(self) -> None:
        self.slot_t, self.send_at = self.DF[:, SLOT_T], self.DF[:, SEND_AT]
        self.reply_win = self.DF[:, RW0:RW1 + 1]
        self.slot_k, self.skips = self.DI[:, SLOT_K], self.DI[:, SKIPS]

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k not in VIEWS}  # views pickle as copies: made again

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._views()

    @property
    def f5_t(self) -> float:
        return float(self.KF[F5T])

    @f5_t.setter
    def f5_t(self, t: float) -> None:
        self.KF[F5T] = t

    # ---- each bus's last frames: (start, end), the oldest dropped ----
    def _span(self, k: int, a: float, e: float) -> None:
        BI, W = self.BI, self.WR
        h, m, w = int(BI[k, W_HEAD]), int(BI[k, W_LEN]), W.shape[1]
        if m == w:
            h, m = (h + 1) % w, m - 1
            BI[k, W_HEAD] = h
        W[k, (h + m) % w] = a, e
        BI[k, W_LEN] = m + 1

    def _spans(self, k: int) -> list:
        h, m, w = int(self.BI[k, W_HEAD]), int(self.BI[k, W_LEN]), self.WR.shape[1]
        return self.WR[k, (h + np.arange(m)) % w].tolist()

    # ---- the frame log (tests/test_fwsend_pin.py) ----
    def log(self, rows: int) -> None:
        """Keep every frame sent from now: (drive, plant s, bytes, F5 target, F5 speed field: NaN else)."""
        self.LG, self.KF[NLOG] = np.full((rows, 5), np.nan), 0

    def logged(self) -> np.ndarray:
        if (n := int(self.KF[NLOG])) > len(self.LG):
            raise RuntimeError(f"{n} frames sent, {len(self.LG)} kept: log more rows")
        return self.LG[:n]

    def _logs(self, i: int, nbytes: int, fn) -> None:
        n = int(self.KF[NLOG])
        if n < len(self.LG):
            self.LG[n, :3] = i, self.p.t, nbytes
            if (x := getattr(fn, "x", None)) is not None:
                self.LG[n, 3:] = x, fn.speed
        self.KF[NLOG] = n + 1

    # ---- the kernel's buses ----
    def _kernel(self) -> tuple[float, float]:
        """Mark the buses the kernel sends the slot frames of (both drives locked and on, nothing
        held, streaming) and bring their rows up to date: -> (the first of those slots' send times,
        the first send due otherwise: `_send_wake` without them)."""
        KF, BI, DF = self.KF, self.BI, self.DF
        on = self.delivery == "locked" and self.state == "on" and bool(self.play) and not self.shape
        KF[ON] = on
        if not on:
            return math.inf, self._send_wake()
        pat, slot_t, k_of, send_at = self.pattern, self.slot_t, self.slot_k, self.send_at
        mine, w = math.inf, self.tim_next
        any_on = False
        for k, b in enumerate(self.bus):
            l0, l1 = b.legs
            e = (self.drives[l0] == "on" and self.drives[l1] == "on" and slot_t[l0] < math.inf
                 and slot_t[l1] < math.inf and not self.acq_hold[l0] and not self.acq_hold[l1] and not self.held[b])
            BI[k, ELIG] = e
            for j in b.legs:
                s = float(send_at[j])
                if e:
                    tk = self.ticks[j]
                    DF[j, PHASE], DF[j, PERIOD], DF[j, ORIGIN] = tk.phase, tk.period, self.c[j]
                if e and k_of[j] < pat - 1:
                    mine = min(mine, s)
                else:
                    w = min(w, s)
            any_on = any_on or e
            if self.held[b] and (a := self._acquiring(b)) < math.inf:
                w = min(w, a)
        if any_on:
            KF[SPEED], KF[FIELD] = self.speed * RPM, self.speed
            KF[SLEW] = f5_slew(self.acc) * self.p.bank.slew_scale
        else:
            KF[ON] = 0
        return mine, w
