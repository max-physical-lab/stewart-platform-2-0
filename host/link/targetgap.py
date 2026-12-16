"""The TARGET stream's two host-side facts: the largest gap between two TARGETs written, and the fault a bench injects into that stream.

The gap, over the last WINDOW_S, is the one figure the control loop's latency is judged by (the G474 reports host_quiet when FW_USB_QUIET = 0.25 s
passes without one, and holds at the measured pose until one comes). /api/deploy serves it, and jobdesk starts other work on this Mac only while it
is well inside that bound. LinkCore calls it under its stats lock.

The fault (`link inject`, #1118) exercises the G474's side of a bad link while the hub keeps running: only TARGET frames pass here, so a Stop, a
Release or a CONFIG is never touched."""

from __future__ import annotations

import time
from collections.abc import Callable

WINDOW_S = 10
FAULTS = ("drop", "delay", "repeat")
FLUSH_LATE_S = (
    0.2  # held TARGETs not flushed this long after their window: the stream was not flowing, and they are dropped
)


class TargetGap:
    def __init__(self) -> None:
        self.last: float | None = (
            None  # link time of the last TARGET written with the drives on; None: none to measure from
        )
        self.beat: float | None = (
            None  # perf_counter beside `last`: the stall watch's (link time is the emulator's own clock there)
        )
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


class TargetFault:
    """One armed window on the link clock. `drop`: nothing is written. `delay`: the frames are kept and written together, with their old tags,
    before the first one after the window. `repeat`: each frame is followed by the window's first one again (a tag the G474 has passed)."""

    def __init__(self) -> None:
        self.mode: str | None = None
        self.start = self.end = 0.0
        self.held: list[object] = []

    def arm(self, mode: str, now: float, after: float, secs: float) -> None:
        if mode not in FAULTS:
            raise ValueError(f"link inject: {mode!r} is not one of {', '.join(FAULTS)}")
        self.mode = mode
        self.start = now + after
        self.end = now + after + secs
        self.held = []

    def write(
        self, frame: object, now: float, on: bool, write: Callable[..., object], sent: Callable[..., object]
    ) -> None:
        """`write` what goes down at `now` in place of `frame`, telling `sent` of each."""
        for f in self.frames(frame, now, on):
            write(f)
            sent(now, f)

    def frames(self, frame: object, now: float, on: bool) -> list[object]:
        """What to write at `now` in place of `frame`."""
        if self.mode is None or now < self.start:
            return [frame]
        if (
            not on
        ):  # (a Stop or a fault ended the window: nothing kept from before it may reach a machine enabled later)
            self.mode, self.held = None, []
            return [frame]
        if now >= self.end:
            held = self.held if self.mode == "delay" and now < self.end + FLUSH_LATE_S else []
            self.mode, self.held = None, []
            return [*held, frame]
        if self.mode == "drop":
            return []
        if self.mode == "delay":
            self.held.append(frame)
            return []
        if not self.held:
            self.held.append(frame)
            return [frame]
        return [frame, self.held[0]]
