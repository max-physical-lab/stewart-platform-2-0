"""How late the daemon's 800 Hz ticks ran, as its telemetry says, and the last stall among them (`RtRunner.period`, `RtRunner.stalls`)."""

from __future__ import annotations

import time

from host.base.fwcfg import const
from host.rtclient.protocol import Telemetry

_USB_QUIET_MS = const("USB_QUIET") * 1e3


class LoopStats:
    def __init__(self, rate: float) -> None:
        self.rate = rate
        self.p50_ms = 0.0
        self.p99_ms = 0.0
        self.max_ms = 0.0
        self._stall: tuple[float, float] | None = None

    def update(self, snap: Telemetry) -> None:
        self.p50_ms, self.p99_ms, self.max_ms = snap.jitter_p50_ms, snap.jitter_p99_ms, snap.jitter_max_ms
        if snap.jitter_max_ms >= _USB_QUIET_MS:
            self._stall = (time.monotonic(), snap.jitter_max_ms)

    def summary(self) -> dict[str, float]:
        return {"p50_ms": self.p50_ms, "p99_ms": self.p99_ms, "max_ms": self.max_ms, "rate_hz": self.rate}

    def over(self, quiet_s: float, hold_s: float) -> tuple[float, float, str] | None:
        stall = self._stall
        if stall is None:
            return None
        at, ms = stall
        ago = time.monotonic() - at
        if ago >= hold_s or ms < quiet_s * 1e3:
            return None
        return (ms, ago, "sp2-daemon")
