"""The daemon's telemetry counts whose rise gets a row in the link log: the daemon only counts these, so without the row nothing says when."""

from __future__ import annotations

import math

from host.base.eventlog import EventLog

from .protocol import Telemetry

# host s: the rise of a count is said in a row at most this often
SAY_EVERY_S = 1.0


class Rises:
    """What one link has said of its daemon's counts."""

    def __init__(self) -> None:
        # each count's total at the last row said, and that row's host time
        self._said: dict[str, tuple[int, float]] = {}

    def clear(self) -> None:
        """Another daemon: its counts start from 0."""
        self._said.clear()

    def watch(self, log: EventLog, snap: Telemetry, now: float) -> None:
        """A row for each count of `snap` that rose, at most once a second (the rise since the last row, the total, the daemon's tick):
        - `rt_spacing_violations` (#1495): the pose filter stepped on tag spacings outside the window its stops are proved for, so a stop
          planned for the window is no longer carried out for every spacing.
        - `rt_stream_expired` (#1876): no pose target came within the last one's TTL, so the daemon braked the plate and held it there; with the
          age the plate's command had reached and the link time of the frame."""
        self._say(log, "rt_spacing_violations", snap.spacing_violations, now, ticks=snap.ticks)
        if snap.engine is not None:
            row = {"ticks": snap.ticks, "aim_age_ms": snap.aim_age_ms, "link_s": snap.link_s}
            self._say(log, "rt_stream_expired", snap.engine["stream_expiries"], now, **row)

    def _say(self, log: EventLog, what: str, total: int, now: float, **row: float | None) -> None:
        """A count that went back is a daemon that restarted: taken as the new base, not a rise."""
        seen, at = self._said.get(what, (0, -math.inf))
        if total < seen:
            self._said[what] = (total, at)
        elif total > seen and now - at >= SAY_EVERY_S:
            log.add(what, total=total, new=total - seen, **row)
            self._said[what] = (total, now)
