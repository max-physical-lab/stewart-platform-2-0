"""What is only counted, or carried by the daemon's telemetry, and the link log gets a row of when it moves, for without the row nothing says when: the
counts that rose, and the board's firmware id."""

from __future__ import annotations

import math

from host.base.eventlog import EventLog

from .protocol import Telemetry

# host s: the rise of a count is said in a row at most this often
SAY_EVERY_S = 1.0


class Rises:
    """What has been said so far of some counts, and of the board's firmware."""

    def __init__(self) -> None:
        # each count's total at the last row said, and that row's host time
        self._said: dict[str, tuple[int, float]] = {}
        self._fw: int | None = None  # the firmware id of the last row said

    def clear(self) -> None:
        """Another daemon: its counts start from 0, and its board is said again."""
        self._said.clear()
        self._fw = None

    def watch(self, log: EventLog, snap: Telemetry, now: float) -> None:
        """A row for each count of `snap` that rose, at most once a second (the rise since the last row, the total, the daemon's tick):
        - `rt_spacing_violations` (#1495): the pose filter stepped on tag spacings outside the window its stops are proved for, so a stop
          planned for the window is no longer carried out for every spacing.
        - `rt_stream_expired` (#1876): no pose target came within the last one's TTL, so the daemon braked the plate and held it there; with the
          age the plate's command had reached and the link time of the frame.
        And `firmware` (#1893) when the board's id is first heard or is another than the last (`was`): the image this log is of, which
        bench/catalog.py and host/analysis/followfault.py read."""
        if snap.fw and snap.fw != self._fw:
            log.add("firmware", fw=snap.fw, was=self._fw)
            self._fw = snap.fw
        self.say(log, "rt_spacing_violations", snap.spacing_violations, now, ticks=snap.ticks)
        if snap.engine is not None:
            row = {"ticks": snap.ticks, "aim_age_ms": snap.aim_age_ms, "link_s": snap.link_s}
            self.say(log, "rt_stream_expired", snap.engine["stream_expiries"], now, **row)

    def say(self, log: EventLog, what: str, total: int, now: float, **row: float | None) -> None:
        """A row if the count `what` rose, at most once a second. One that went back is a daemon that restarted: taken as the new base, not a rise."""
        seen, at = self._said.get(what, (0, -math.inf))
        if total < seen:
            self._said[what] = (total, at)
        elif total > seen and now - at >= SAY_EVERY_S:
            log.add(what, total=total, new=total - seen, **row)
            self._said[what] = (total, now)
