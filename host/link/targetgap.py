"""The largest gap between two TARGETs written while the drives were on, over the last WINDOW_S: the one figure the control loop's latency is
judged by (the G474 reports host_quiet when FW_USB_QUIET = 0.25 s passes without one, and holds at the measured pose until one comes). /api/deploy serves it, and jobdesk starts other work on this Mac
only while it is well inside that bound. LinkCore calls it under its stats lock."""

from __future__ import annotations

import time

WINDOW_S = 10


class TargetGap:
    def __init__(self) -> None:
        self.last: float | None = None  # link time of the last TARGET written with the drives on; None: none to measure from
        self.beat: float | None = None  # perf_counter beside `last`: the stall watch's (link time is the emulator's own clock there)
        self.worst: dict[int, float] = {}  # whole second of link time -> the largest gap that ended in it (s)

    def note(self, now: float, on: bool) -> None:
        """A TARGET was written at `now`, with the drives `on` or not."""
        if on and self.last is not None:
            second = int(now)
            if second not in self.worst:
                self.worst = {k: v for k, v in self.worst.items() if k > second - WINDOW_S}
            self.worst[second] = max(self.worst.get(second, 0.0), now - self.last)
        self.last = now if on else None
        self.beat = time.perf_counter() if on else None

    def ms(self, now: float, up: bool) -> float:
        """The figure at `now` in ms. `up`: the link stands, so the gap still open counts too (a sender stalled right now); on a lost link
        the board has already released, and that gap would grow for good."""
        still = now - self.last if up and self.last is not None else 0.0
        return round(1000 * max([still, *(v for k, v in self.worst.items() if k > int(now) - WINDOW_S)]), 1)
