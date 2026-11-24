"""The locked delivery's slots (host/fwsend.py "locked"; docs/hardware/g474-delivery.md
§4): a mixin of host/fwsend.py Send. Per drive the next slot is its tick
`slot_t` (G474 s) and its place in the pattern `slot_k` (0 … f5n − 1 an
F5, f5n … pattern − 1 a gap), sent at `send_at` (plant s): AIM of a period
before the tick, less its wire time. Per bus the frames due go earliest tick
first (`_dispatch`); a gap read's reply has its window kept clear; the drives
of a bus read STAGGER apart; a drive not locked yet reads in a locked bus
mate's gap (`_acquire`). The dispatch is earliest-deadline-first
(Liu & Layland 1973), non-preemptive as a CAN controller is, with a frame
that would miss its deadline dropped (firm deadlines) rather than sent late.
"""

from __future__ import annotations

import math

import numpy as np

from balance.can import frame_time

from .fwbase import FwBase

AIM = 0.75  # of a tick period: a slot frame aimed to arrive this far before its tick
REPLY_GUARD = 0.11e-3  # s kept clear about a reply's window: REPLY_C known to ±0.1 ms (its boot calibration)
LATE_GUARD = 30e-6  # s: a slot frame arrives at least this long before its tick (else it is skipped)
STAGGER = 2.5  # ticks: the drives of a bus read this far apart at least
F5_TX, ASK_TX = frame_time(8), frame_time(2)


class Slots(FwBase):
    def _wire(self, i: int) -> float:
        return F5_TX if self.slot_k[i] < self.f5n else ASK_TX

    def _dispatch(self, b, t: float) -> None:
        """Bus b's slot frames due by t, earliest tick first. A frame that would be on the wire
        while a gap read's reply is due there (a reply that waits for the bus says nothing of its
        tick) waits for the reply's end if it still arrives LATE_GUARD before its tick behind
        the frames already waiting for it and one more (the other drive's, due meanwhile; else it
        goes: that reply's sample is lost). One that
        would arrive later than that (the bus busy) is skipped: served a tick late, every frame
        after it would be too, until a gap; the hold before it runs a tick longer instead.
        A bus the plant kernel may send for, with no gap read among its frames due: the kernel's
        code (host/fwkernel.py; the same operations)."""
        if self._sent_by_kernel(b, t):
            return
        waiting = 0
        while True:
            due: list[int] = [j for j in b.legs if self.send_at[j] <= t]
            if not due:
                return
            j = min(due, key=lambda j: self.slot_t[j])
            wire, dead = self._wire(j), self.slot_t[j] / self.g - LATE_GUARD  # the latest it may arrive
            go = max(t, b.free)
            if go + wire > dead:
                self.skips[j] += 1
                self._slot(j, skip=True)
                continue
            quiet = [r1 for r0, r1 in self.reply_win[list(b.legs)] if go + wire > r0 - REPLY_GUARD
                     and go < r1 + REPLY_GUARD]
            if quiet:
                after = max(quiet) + REPLY_GUARD
                if after + self.p.m.opt.timestep + (waiting + 2) * F5_TX <= dead:  # (on the step after; one more may cut in)
                    self.send_at[j] = after
                    waiting += 1
                    continue
            self._slot(j)

    def _send_time(self, i: int) -> float:
        return (self.slot_t[i] - AIM * self.ticks[i].period) / self.g - self._wire(i)

    def _slot(self, i: int, skip: bool = False) -> None:
        """Drive i's slot: its F5 (the hold to the next F5's tick), or the gap's read; none if skipped."""
        tk, tau, k = self.ticks[i], self.slot_t[i], self.slot_k[i]
        P = tk.period
        if skip or self.drives[i] != "on":  # (a drive tripped: off the slots on the timer's next tick)
            if k == self.f5n - 1:
                self._unhold(i)  # no quiet gap after it: its partner's read waits
        elif k < self.f5n:
            nxt = tau + P * (1 if k + 1 < self.f5n else self.pattern - k)
            self._stream(i, (tau + nxt) / 2)
            if k == (self.f5n - 2) % self.pattern:
                self._acquire(i, None)
            elif k == self.f5n - 1:
                self._acquire(i, nxt - P)
        else:
            self.gaps[i] += 1
            if self.gaps[i] >= self.read_gaps and not self._partner_read(i, tau) and not self._yields(i, tau):
                self.gaps[i] = 0
                self.read_at[i] = tau
                asks, self.read_slot[i] = self.asks[i], math.inf
                self._read(np.arange(self.p.n) == i)
                if self.asks[i] > asks:  # asked (none while one is out, C2)
                    self._expect_reply(i, tau)
            if k == (self.f5n - 2) % self.pattern:  # (a pattern of one F5: the tick before it is a gap)
                self._acquire(i, None)
        self.slot_t[i] = tk.time(tk.index(tau + P / 2))
        self.slot_k[i] = (k + 1) % self.pattern
        self.send_at[i] = self._send_time(i)

    def _acquire(self, i: int, gap: float | None) -> None:
        """Locked drive i's last F5 before its gap (at `gap`, G474 s) is out: the bus stays quiet
        till its next F5 goes (~1.75 ms), so a read of its partner not locked yet goes now (its
        reply, wherever its tick falls, then in clear), unless i reads at that gap; i's read
        then waits a gap (`read_at`). A tick before (gap None) the partner's timer F5s stop
        (acq_hold) so that none is still queued in it when the read arrives (it would go first,
        the reply a tick later, past the quiet)."""
        for j in self.wire[i].legs:
            if j == i or math.isfinite(self.slot_t[j]) or self.drives[j] != "on":
                continue
            due = np.isnan(self.asked[j]) and self.p.t - self.acq_t[j] >= 0.9 / self.read_hz \
                and self.p.t >= self.quiet[j]  # (it goes first: i's own read waits a gap)
            if gap is None:
                self.acq_hold[j] = due
            elif self.acq_hold[j]:
                self.acq_hold[j] = False
                if due:
                    self.acq_t[j], self.read_at[j], self.read_slot[j] = self.p.t, gap, math.inf
                    self._read(np.arange(self.p.n) == j)

    def _unhold(self, i: int) -> None:
        """Drive i's gap will not be quiet (its frame skipped, it off its tick): its partner's
        timer F5s, held for a read in that gap, go again."""
        for j in self.wire[i].legs:
            if j != i:
                self.acq_hold[j] = False

    def acquiring_by_partner(self) -> np.ndarray:
        """Each drive whose reads its locked partner's gaps carry (while sending), not the read slots."""
        out = np.zeros(self.p.n, bool)
        if self.delivery != "locked" or not self.bus:
            return out
        for b in self.bus:
            for j in b.legs:
                partner = any(math.isfinite(self.slot_t[i]) for i in b.legs if i != j)
                out[j] = self.drives[j] == "on" and not math.isfinite(self.slot_t[j]) and partner
        return out

    def _partner_read(self, i: int, tau: float) -> bool:
        """Another drive on i's bus reads within STAGGER ticks of tau (its reply and the F5s after
        both would not fit before their ticks): i reads at its next gap instead."""
        return any(abs(tau - self.read_at[j]) < STAGGER * self.ticks[i].period for j in self.wire[i].legs if j != i)

    def _yields(self, i: int, tau: float) -> bool:
        """Another drive on i's bus, locked and waiting longer for its read, has its next gap within
        STAGGER ticks of i's at tau: i lets it read first (with a read every gap, `read_gaps` 1,
        the first to its gap would take every one)."""
        for j in self.wire[i].legs:
            if j != i and math.isfinite(self.slot_t[j]) and self.drives[j] == "on" and np.isnan(self.asked[j]) \
                    and self.gaps[j] + 1 >= self.read_gaps and self.gaps[j] + 1 > self.gaps[i]:  # (one that will read)
                gap = self.slot_t[j] + max(0, self.f5n - int(self.slot_k[j])) * self.ticks[j].period
                if abs(gap - tau) < STAGGER * self.ticks[i].period:
                    return True
        return False

    def locked(self) -> np.ndarray:
        """Each drive on its own tick now."""
        return np.isfinite(self.slot_t)
