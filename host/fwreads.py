"""The G474's reads of its drives (docs/hardware/controller-g474.md §3, §5):
a mixin of host/firmware.py G474 (its fields: p, bus, wire, N, c, q, …).
Over the buses a read is a request served on a drive tick and answered
over the bus: one outstanding per drive (C2), given up on after NO_REPLY,
a reply asked before a 0x92 or 0x3D (an epoch) dropped. Lumped drives
(the validated models): answered at once, the encoders now.
"""

from __future__ import annotations

import numpy as np

NO_REPLY = 0.15  # s a request may go unanswered (C2)


class Reads:
    # ---- reads ----
    def _theta(self) -> np.ndarray:
        """Each shaft now (motor rad from pose 0): what the encoders measure."""
        p = self.p
        return self.N * (p.cranks()[0] - p.q0)

    def _read(self, which: np.ndarray, truth: bool = False) -> None:
        """0x31 and the flags of the drives `which`: over the bus, or (lumped, or
        `truth`) the encoders now."""
        if self.bus and not truth:
            for i in np.flatnonzero(which & (self.p.t >= self.quiet)):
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
            if self.state not in ("off", "booting"):  # nothing runs: it shows, and Enable waits for a clear
                self._fail(f"leg {i}: stall trip (0x9D)", trip=True)
        elif not enabled and self.drives[i] == "on" and self.state == "on":  # §6: 0x3A = 0 is a fault too
            self.drives[i] = "off"
            self._fail(f"leg {i}: disabled (0x3A = 0) while on")

    def _request(self, i: int, read, done) -> None:
        """Ask drive i: done(read(drive) as it answers, t the reply is in).
        Lumped: answered at once. One outstanding per drive (C2)."""
        dv, t = self.p.drives[i], self.p.t
        if not self.bus:
            done(read(dv), t)
            return
        if not np.isnan(self.asked[i]):
            return
        self.asks[i] += 1
        self.asked[i], ep, k = t, self.epoch[i], self.asks[i]
        self.wake = min(self.wake, t + NO_REPLY)

        def answered(tr, v):
            if k != self.asks[i]:  # given up on: a newer request is out (or none)
                return
            self.asked[i], self.misses[i] = np.nan, 0
            if ep == self.epoch[i]:
                done(v, tr)

        def served(ts):
            v = read(dv)
            self.wire[i].send(ts, 8, lambda tr: answered(tr, v))
        self._tx(i, 2, lambda ta: dv.request(ta, served))
