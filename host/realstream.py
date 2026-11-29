"""The real platform's stream (P1.14 criterion 1; the verb is host/streamverb.py): a host mode that follows a stream of poses through the one
stream filter (host/setpoint.py StreamFilter) on the real machine's budget table (host/budgettable.py, built from StreamBudget). The table is
the bound the room comes from; a target the table does not hold is refused before the mode is installed. No simulator on this path.

Installed by `live.drive` like a move (host/realmove.py): the host's tick asks it for the pose each tick (`pose(t, host)`), a re-target while
it runs is `set(pose)` (the same mode, no new install), a Stop ends it (the host's mode is replaced, as for any other mode).
"""

from __future__ import annotations

import numpy as np

from .setpoint import StreamFilter


class Stream:
    """Host mode: the shaped setpoint follows the latest target at the table's room, from the pose `start` at host time `t0`."""

    def __init__(self, budget, start, t0: float):
        self.t0 = t0
        self.filter = StreamFilter(budget, start=np.asarray(start, float))
        self.filter.reset(np.asarray(start, float))

    def set(self, pose) -> None:
        """The latest target from the page: the filter takes it at its budget (stopped short where gravity leaves no room: take_refusal)."""
        self.filter.set(pose)

    def pose(self, t: float, host) -> np.ndarray:
        return self.filter.at(t)

    def over(self, t: float) -> bool:
        return False  # a stream ends by a Stop, a target change or the machine leaving `on`, never by time

    def state(self, t: float) -> dict:
        """The frame's `stream` (host/report.py's): the target it follows, and whether it is still on its way."""
        return {"target": self.filter.target.tolist(), "moving": self.filter.moving()}

    def take_refusal(self) -> str | None:
        """Why the stream last stopped short of a gravity limit (once), else None."""
        return self.filter.take_refusal()
