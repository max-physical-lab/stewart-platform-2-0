"""How far behind real time the host reads the G474, and when that is a stuck reader and not a stall (#1109, #1115).

A STATUS carries the G474's own clock. `LagWatch.made` turns it into the link time the frame left (the least arrival − G474 time held, so a
steady pipe latency is zero); `lag` = arrival − that. A host stall of 0.3 s shows as a lag of 0.3 s that the reader clears at once: it decodes
~50 times what the G474 sends (cost per STATUS measured 23 us on felix against 1.25 ms between STATUS). A reader that does NOT clear it is in
another regime: on 12-14 the real link's reads came back 2040 B at a time, 32 times a second (55 KB/s against the G474's 106 KB/s), and the
lag grew 0.55 s per second to 17.5 s; every host decision in that stretch (a turn-jump guard, a `power stop` judged "never processed") was
made on frames that old, until a reconnect emptied the pipe.

`LagWatch.note` says what to do about it. It looks once per `window`: a lag above `floor` that has not fallen by a tenth since the last look is a
reader that is not catching up. `floor` is the G474's own host-silence budget (FW_USB_QUIET): below it the G474 has not yet judged its host
silent, and a lag that small is a stall about to clear. The first answer is "flush" (throw the input away: STATUS is state, the next frame
tells it again); if `give_up` windows in a row did not help the answer is "give_up" (the link is declared lost and a reconnect empties the pipe,
which is what ended the lag on 12-14)."""

from __future__ import annotations

import math
from typing import Protocol, runtime_checkable

from host.base.fwcfg import const

RISE = const("RISE")  # s per s a least latency may rise (the crystals drift either way; host/clock/model.py, fw_cfg.h)

FLOOR = const("USB_QUIET")  # s: a lag the G474 itself would not yet call a silent host
WINDOW = 0.5  # s between two looks: a reader at 50 x the G474's rate clears a stall in a small part of it
KEEP = 0.9  # a lag that is still this much of what it was a window ago has not been caught up on
GIVE_UP = 4  # windows in a row (2 s) with the lag stuck above the floor before a flush is given up on


@runtime_checkable
class Flushable(Protocol):
    def flush_input(self) -> None: ...  # throw away what the port received and the host has not read


def flush(tp: object) -> bool:
    """Throw away `tp`'s unread input; False when it has none to throw (a pipe or an emulator: nothing sits in an OS buffer) or the port is gone."""
    if not isinstance(tp, Flushable):
        return False
    try:
        tp.flush_input()
    except (OSError, ValueError):  # (pyserial's errors are OSErrors; a closed port is a ValueError)
        return False
    return True


class LagWatch:
    def __init__(self, floor: float = FLOOR, window: float = WINDOW, give_up: int = GIVE_UP) -> None:
        self.floor, self.window, self.give_up = floor, window, give_up
        self.mark: tuple[float, float] | None = None  # (link time, lag) at the last look
        self.stuck = 0  # looks in a row that found it stuck
        self.least, self.g = (
            math.nan,
            math.nan,
        )  # s: the least STATUS arrival − its G474 time (all connections), and the last G474 time
        self.lag, self.act = 0.0, ""  # the newest STATUS's lag, and what the last look asked for that nobody took yet

    def made(self, g: float, now: float) -> float:
        """The link time a STATUS stamped `g` (G474 s) left, as the least arrival − G474 time puts it: `now` less how late this one is. The
        deaf check counts the TARGETs written before then, not before it was read: a host whose reader fell behind (a hub starting on a
        loaded felix read STATUS up to 2.3 s old, 12-04, #315) reads counts from before its TARGETs went out, and until 12-04 that was a
        deaf G474 and a reconnect, whose stale STATUS made the next one (5–64 losses in a hub's first 30 s). The least is kept across
        connections (a reconnect's first STATUS may be its oldest) and leaks up RISE s per s (the crystals drift); a G474 time that goes
        back is a G474 that restarted: anew. No G474 time: `now`."""
        if not math.isfinite(g):
            return now
        d = now - g
        if math.isnan(self.least) or not g >= self.g:
            self.least = d
        else:
            self.least = min(self.least + RISE * (g - self.g), d)
        self.g = g
        return g + self.least

    def note(self, now: float, lag: float) -> str:
        """One STATUS's lag at link time `now`: "" (nothing), "flush" or "give_up" (also left in `act` until `take`n)."""
        self.lag = lag
        answer = self._look(now, lag)
        self.act = answer or self.act
        return answer

    def take(self) -> str:
        """The act asked for, once."""
        act, self.act = self.act, ""
        return act

    def _look(self, now: float, lag: float) -> str:
        if self.mark is None:
            self.mark = (now, lag)
            return ""
        t0, l0 = self.mark
        if now - t0 < self.window:
            return ""
        self.mark = (now, lag)
        if lag > self.floor and l0 > self.floor and lag >= KEEP * l0:
            self.stuck += 1
            return "give_up" if self.stuck >= self.give_up else "flush"
        self.stuck = 0
        return ""

    def reset(self) -> None:
        """A new connection: the pipe is new."""
        self.mark = None
        self.stuck = 0
        self.lag = 0.0
        self.act = ""
