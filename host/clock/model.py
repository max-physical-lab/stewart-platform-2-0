"""One device's clock mapped to the host's: θ = device time − host time (docs/hardware/controller-g474.md §5: the G474 stamps its
encoder reads with its own TIM time, not the PC's; the ESP32 its IMU samples with its esp_timer clock).

Two least latencies, each a leaky minimum that rises `rise` s per host s (the crystals drift either way):
- uplink, `up`: the least arrival − device time of what the device sends (`sample`). An arrival more than `rebase` s above it starts it
  again (the device restarted: its clock from 0, and a leak would keep the old clock for hours).
- downlink, `off`: the least device time − host send time of what the host sends. The G474 keeps its own (its playout's, fw_play.c) and
  reports it in each STATUS (`sample(..., off=)`); a device that only answers pings has it kept here (`ping`).
θ is then NTP's (RFC 5905 §8): (off − up) / 2, exact when the two least latencies are equal (ASSUMED: one pipe each way, alike). With no
downlink offset yet (no host frame in yet; lumped drives: none ever; no ping answered), or one of another host clock (off + up further
than `rebase` from 0: a previous host's, kept until this host's frames come) θ = −up, the uplink's least latency in it (lumped, at once: 0,
the stamps as they are). Until 12-04 this was the ClockSync class of host/link (clocksync, removed), G474 only; its θ is kept to the bit
(tests/test_clock_replay.py replays a G474 raw log through both).
"""

from __future__ import annotations

import math


class ClockModel:
    """`rise`: s per s a least latency may rise; `rebase`: s an arrival − device time may sit above the least before it is a new device
    clock (a restart: time from 0), not latency. The caller gives both (the G474's: host/base/fwcfg.py RISE, PLAY_REBASE): nothing
    here reads a device's configuration."""

    def __init__(self, rise: float, rebase: float):
        self.rise, self.rebase = rise, rebase
        self.up = math.nan  # s: the least arrival − device time, leaking up
        self.seen: float = -math.inf  # host s of the last sample taken
        self.now: float = -math.inf  # its device time
        self.theta = math.nan  # s: device time − host time; NaN until a sample (or a mirrored fit) sets it: unknown, never a guessed 0 (#1667)
        self.off = math.nan  # s: the downlink's least device time − host send time (the device's report or the pings')
        self._ping_t = -math.inf  # host s of the last ping that fed `off` (its leak)

    def sample(self, t: float, dev: float, off: float | None = None) -> bool:
        """A sample stamped `dev` (device s) in by host time `t`; `off`: the device's own downlink offset riding it (the G474's STATUS),
        None: keep the one the pings made. False: not taken (no device time, or the last one again)."""
        if not math.isfinite(dev) or not math.isfinite(t) or dev == self.now:
            return False
        d = t - dev
        if math.isnan(self.up) or d > self.up + self.rebase:  # (the device restarted: its clock from 0, not latency)
            self.up = d
        else:
            self.up = min(self.up + self.rise * (t - self.seen), d)
        self.seen, self.now = t, dev
        if off is not None:
            self.off = off
        # off + up is the round trip's least latency: further than `rebase` from 0, either way, the offset is another host clock's (a host
        # before this one, or the emulator's stand-in) that this host's frames have not replaced yet (none go while it is off or
        # stopped): not this link's, unused. Either way: a previous hub's link time began earlier (larger tags: off + up below −REBASE;
        # felix 11-30, −5241 s, θ 2620 s off: no vision frame found a read), the stand-in's tags from −1000 s (above).
        self._theta()
        return True

    def _theta(self) -> None:
        self.theta = (
            -self.up
            if math.isnan(self.off) or math.isnan(self.up) or abs(self.off + self.up) > self.rebase
            else (self.off - self.up) / 2
        )

    def ping(self, sent: float, dev: float, back: float) -> bool:
        """A ping written at host time `sent`, answered with the device's time `dev`, the answer in at `back`: the downlink's offset
        (dev − sent, a leaky minimum like the uplink's) and an uplink sample. An answer more than `rebase` from the least starts it again."""
        if math.isnan(dev) or back < sent:
            return False
        d = dev - sent
        if math.isnan(self.off) or abs(d - self.off) > self.rebase:
            self.off = d
        else:
            self.off = min(self.off + self.rise * (sent - self._ping_t), d)
        self._ping_t = sent
        stale = (
            self.now - self.rebase < dev <= self.now
        )  # (the answer already taken as a one-way sample, and perhaps later ones: once)
        if stale or not self.sample(back, dev):
            self._theta()
        return True

    def note(self) -> str:
        """θ and what it was made of, for a diagnosis. Unknown θ (no sample yet) and a θ this host did not fit itself
        (the REAL runner mirrors the daemon's fit into `theta`; its up/off were never sampled here) say so, instead of
        reading as a fit made of NaNs (#1667)."""
        if math.isnan(self.theta):
            return "θ unknown (no sample yet)"
        if math.isnan(self.up) or math.isnan(self.off):
            return f"θ {self.theta:+.4f} s (mirrored from the daemon's fit; no host-side samples)"
        return f"θ {self.theta:+.4f} s (uplink least {self.up * 1e3:.2f} ms, downlink offset {self.off:+.4f} s)"

    def local(self, t: float) -> float:
        """The device's time at host time t."""
        return t + self.theta

    def host(self, dev: float) -> float:
        """The host's time at device time `dev`."""
        return dev - self.theta
