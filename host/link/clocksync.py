"""The host's map from the G474's clock to its own (audit A30a;
docs/hardware/controller-g474.md §5: the G474 stamps its encoder reads with
its own TIM time, not the PC's). Each status carries the G474's time when
it went out (`now`) and the G474's own least offset of the host's frames
(`off`: the G474's playout's, fw_play.c: G474 time − host tag, the downlink's least
latency in it). The host keeps the uplink's, a leaky minimum of its arrival
− `now` that rises RISE s per s as the G474's does (the crystals drift
either way) and starts again from an arrival more than REBASE s above it
(the G474 restarted: a leak would keep the old clock for hours). The clock offset θ (G474 time = host time + θ) is then NTP's
(RFC 5905 §8): (off_down − off_up) / 2, exact when the two least latencies
are equal (ASSUMED: one USB pipe each way, alike). Before the G474 has an
offset (no host frame in yet; lumped drives: none ever), or one of another
host clock (off_down + off_up further than REBASE from 0: a previous host's, kept until this
host's frames come) θ = −off_up, the uplink's least latency in it (lumped, at
once: 0, the stamps as they are).
"""

from __future__ import annotations

import math


from .fwcfg import const

REBASE = const("PLAY_REBASE")  # s: an arrival − tag this far above the offset is a new host clock (a session begun later: tags from 0), not latency

RISE = const("RISE")  # s per s the clock offset may rise (the firmware's, fw_cfg.h)


class ClockSync:
    def __init__(self):
        self.up = math.nan  # s: the least arrival − now, leaking up
        self.seen = self.now = -math.inf  # host s of the last status taken, its `now`
        self.theta = 0.0  # s: G474 time − host time
        self.off = math.nan  # s: the last status's downlink offset (the G474's Playout: G474 time − host tag)

    def status(self, t: float, st) -> None:
        """A status in by host time t (a new one: its `now` not seen before)."""
        if math.isnan(st.now) or st.now == self.now:
            return
        d = t - st.now
        if math.isnan(self.up) or d > self.up + REBASE:  # (the G474 restarted: its clock from 0, not latency)
            self.up = d
        else:
            self.up = min(self.up + RISE * (t - self.seen), d)
        self.seen, self.now, self.off = t, st.now, st.off
        # off + up is the round trip's least latency (ms): further than REBASE from 0, either way, the G474's offset is another host clock's
        # (a host before this one, or the emulator's stand-in) that this host's frames have not replaced yet (none go while it is off or
        # stopped): not this link's, unused. Either way: a previous hub's link time began earlier (larger tags: off + up below −REBASE;
        # felix 11-30, −5241 s, θ 2620 s off: no vision frame found a read), the stand-in's tags from −1000 s (above).
        self.theta = -self.up if math.isnan(st.off) or abs(st.off + self.up) > REBASE else (st.off - self.up) / 2

    def note(self) -> str:
        """θ and what it was made of, for a diagnosis."""
        return f"θ {self.theta:+.4f} s (uplink least {self.up * 1e3:.2f} ms, the G474's downlink offset {self.off:+.4f} s)"

    def local(self, t: float) -> float:
        """The G474's time at host time t."""
        return t + self.theta
