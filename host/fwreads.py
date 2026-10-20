"""The G474's reads of its drives (docs/hardware/controller-g474.md §3, §5):
a mixin of host/firmware.py G474 (its fields: p, bus, wire, N, c, q, …).
Over the buses each read is its own request frame (2 bytes), served on a
drive tick and answered over the bus (0x31 8 bytes, 0x3A and 0x3E 3): one
outstanding per drive (C2), given up on after NO_REPLY, a reply asked
before a 0x92 or 0x3D (an epoch) dropped. A drive's read slot asks one
register, by ROTATION (§3: 0x31 mostly, the flags between), unless a
check wants one first (`want`): the 0x3A that shows an F3 took
(`_fresh`), the 0x3E that tells a trip from a plain 0x3A = 0. Lumped
drives (the validated models): every register at once, the encoders now.
"""

from __future__ import annotations

import numpy as np

from balance import fwread
from balance.can import frame_time
from balance.canbank import ASK
from balance.f5cols import ROT_REGS

from .fwbase import FwBase

NO_REPLY = 0.15  # s a request may go unanswered (C2)
ROTATION = ("pos", "pos", "trip", "pos", "pos", "en")  # a drive's read slots in turn (ASSUMED pattern: §3 sets none)
REPLY = {"pos": 8, "en": 3, "trip": 3}  # bytes of the answer: 0x31, 0x3A, 0x3E (manual 03, 09)
assert tuple(fwread.REGS.index(r) for r in ROTATION) == ROT_REGS  # the kernel's gap reads (balance/f5ask.py)


def _read_pos(dv):
    return dv.read_pos()


def _read_en(dv):
    return dv.enabled


def _read_trip(dv):
    return dv.tripped


class Reads(FwBase):
    def _theta(self) -> np.ndarray:
        """Each shaft now (motor rad from pose 0): what the encoders measure."""
        p = self.p
        return self.N * (p.cranks()[0] - p.q0)

    def _read(self, which: np.ndarray, truth: bool = False, reg: str | None = None) -> None:
        """A read of each drive in `which`: over the bus the register its slot
        is on (or `reg`); lumped (or `truth`) every register, the encoders now."""
        if self.bus and not truth:
            for i in np.flatnonzero(which & (self.p.t >= self.quiet)).tolist():
                r = reg or self.want[i] or ROTATION[self.rot[i] % len(ROTATION)]
                if self._ask(i, r) and not (reg or self.want[i]):
                    self.rot[i] += 1
            return
        th, t = self._theta(), self.p.t
        for i in np.flatnonzero(which & (t >= self.quiet)).tolist():
            dv = self.p.drives[i]
            dv.poll(t)
            self.asks[i] += 1
            self._got_pos(i, th[i] - dv.zero_at, t)
            self._got_trip(i, dv.tripped)
            self._got_en(i, dv.enabled)

    def _ask(self, i: int, reg: str) -> bool:
        dv = self.p.drives[i]
        if self.kreads and dv.clock and "request" not in vars(dv):  # (a drive's own request replaced: a test's fault, the closures)
            return self._kask(i, fwread.REGS.index(reg))
        if reg == "pos":
            return self._request(i, _read_pos, lambda v, t: self._got_pos(i, v, t), answer=REPLY[reg])
        if reg == "en":
            return self._request(i, _read_en, lambda v, t: self._got_en(i, v), answer=REPLY[reg])
        if reg == "trip":
            return self._request(i, _read_trip, lambda v, t: self._got_trip(i, v), answer=REPLY[reg])
        raise KeyError(reg)

    def _kask(self, i: int, reg: int) -> bool:
        """`_request` of register reg as data (balance/fwread.py: the kernel serves and answers it, `_replied`
        when Python delivers its reply): the same request, the same frame on the wire."""
        if not np.isnan(self.asked[i]):
            return False
        t = self.p.t
        self.asks[i] += 1
        self.asked[i], ep, k = t, self.epoch[i], self.asks[i]
        self.wake = min(self.wake, t + NO_REPLY)  # as _rewake would: callers need not
        if len(self.LG):
            self._logs(i, 2, None)
        end = self.wire[i].send_kind(t, 2, ASK, i, int(k), float(ep), float(reg))
        self._span(self.bus_k[i], end - frame_time(2), end)
        return True

    def _replied(self, i: int, tr: float, v: float, k: int, ep: float, reg: int) -> None:
        """A reply to `_kask` delivered by Python (balance/canbank.py BusView.step): the closure's `answered`."""
        if reg == fwread.POS:
            fwread.reply(i, tr, v, k, ep, self.DF, self.DI, self.BI, self.KF, self.WR, *self.tickbank.arrays)
            return
        self._reply(i, tr, fwread.ANSWER[reg], k == self.asks[i])
        if k != self.asks[i]:  # given up on: a newer request is out (or none)
            return
        self.asked[i], self.misses[i] = np.nan, 0
        if ep == self.epoch[i]:
            (self._got_en if reg == fwread.EN else self._got_trip)(i, bool(v))

    def _got_pos(self, i: int, r: float, t: float) -> None:
        q = r / self.N + self.c[i]
        if t > self.t_read[i]:
            self.qd[i] = (q - self.q[i]) / (t - self.t_read[i])
        self.t_read[i], self.q[i] = t, q

    def _got_trip(self, i: int, tripped: bool) -> None:
        self.tripped[i] = tripped
        if self.want[i] == "trip":
            self.want[i] = None
        if tripped and self.drives[i] != "tripped":
            self.drives[i], self.suspect[i] = "tripped", False
            if self.state not in ("off", "booting"):  # nothing runs: it shows, and Enable waits for a clear
                self._fail(f"leg {i}: stall trip (0x9D)", trip=True)
        elif not tripped and self.suspect[i]:
            self.suspect[i] = False
            self._disabled(i)

    def _got_en(self, i: int, enabled: bool) -> None:
        self.enabled[i], self.k_en[i] = enabled, self.asks[i]  # the request this answers (C2: the latest)
        if self.want[i] == "en" and self.asks[i] > self.since[i]:  # one asked before the check does not do
            self.want[i] = None
        if not enabled and self.drives[i] == "on" and self.state == "on":  # §6: 0x3A = 0 is a fault too
            if self.bus:  # a trip shows 0x3A = 0 as well: 0x3E tells them apart, asked next
                self.suspect[i], self.want[i] = True, "trip"
            else:  # lumped: 0x3E came with it
                self._disabled(i)

    def _disabled(self, i: int) -> None:
        if not self.enabled[i] and self.drives[i] == "on" and self.state == "on":
            self.drives[i] = "off"
            self._fail(f"leg {i}: disabled (0x3A = 0) while on")

    def _expect(self, legs) -> None:
        """A check of these legs' 0x3A comes: only a read asked from now on shows it."""
        for i in legs:
            self.since[i], self.want[i] = self.asks[i], "en"

    def _fresh(self, legs) -> bool:
        """Every leg's 0x3A asked after its `_expect`; else those asked next."""
        stale = [i for i in legs if self.k_en[i] <= self.since[i]]
        for i in stale:
            self.want[i] = "en"
        return not stale

    def _request(self, i: int, read, done, ask: int = 2, answer: int = 8, write=None) -> bool:
        """Ask drive i: done(read(drive) as it answers, t the reply is in); a
        setting that replies is sent by write(drive, t arrives, fn(t it replies)).
        Lumped: answered at once. One outstanding per drive (C2): False if one is."""
        dv, t = self.p.drives[i], self.p.t
        if not self.bus:
            if write:
                write(dv, t, lambda ts: None)
            self.asks[i] += 1
            done(read(dv), t)
            return True
        if not np.isnan(self.asked[i]):
            return False
        self.asks[i] += 1
        self.asked[i], ep, k = t, self.epoch[i], self.asks[i]
        self.wake = min(self.wake, t + NO_REPLY)  # as _rewake would: callers need not

        def answered(tr, v):
            if write is None:  # a read's reply leaves on a tick: the drive's clock (host/fwsend.py)
                self._reply(i, tr, answer, k == self.asks[i])
            if k != self.asks[i]:  # given up on: a newer request is out (or none)
                return
            self.asked[i], self.misses[i] = np.nan, 0
            if ep == self.epoch[i]:
                done(v, tr)

        def served(ts):
            v = read(dv)
            self.wire[i].send(ts, answer, lambda tr: answered(tr, v))
        self._tx(i, ask, (lambda ta: write(dv, ta, served)) if write else (lambda ta: dv.request(ta, served)))
        return True
