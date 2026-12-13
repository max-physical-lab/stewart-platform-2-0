"""The real platform's stream (the verb is host/session/streamverb.py): a host mode that follows a stream of poses through the one
stream filter (host/rules/setpoint.py StreamFilter), the simulation's own: host/rules/streambudget.py stream_filter, StreamBudget at the setpoint's pose.
This module loads no simulator (the filter is built by the verb, whose dynamics model is loaded then, never at import).

Installed by `live.drive` like a move (host/served/realmove.py): the host's tick asks it for the pose each tick (`pose(t, host)`), a re-target while
it runs is `set(pose)` (the same mode, no new install), a Stop ends it (the host's mode is replaced, as for any other mode).
"""

from __future__ import annotations

import numpy as np

from host.rules.setpoint import StreamFilter


class Stream:
    """Host mode: the shaped setpoint follows the latest target at its filter's room, from where the filter starts, at host time `t0`."""

    frame = None  # (takes no camera frames: Host.frame reads it on every frame, #345)
    label = "stream"  # the session mode it is (host/contract/modereg.py)

    def __init__(self, filt: StreamFilter, t0: float):
        self.t0 = t0
        self.filter = filt
        self.filter.reset(np.array(filt.x, float))

    def set(self, pose) -> None:
        """The latest target from the page: the filter takes it at its budget (stopped short where gravity leaves no room: take_refusal)."""
        self.filter.set(pose)

    def pose(self, t: float, host) -> np.ndarray:
        return self.filter.at(t)

    def over(self, t: float) -> bool:
        return False  # a stream ends by a Stop, a target change or the machine leaving `on`, never by time

    def state(self, t: float) -> dict:
        """The frame's `stream`: the target it follows, whether it is still on its way, and its filter's bandwidth (rad/s, host/rules/streamband.py)."""
        return {"target": self.filter.goal.tolist(), "moving": self.filter.moving(), "omega": self.filter.omega}

    def take_refusal(self) -> str | None:
        """Why the stream last stopped short of a gravity limit (once), else None."""
        return self.filter.take_refusal()
