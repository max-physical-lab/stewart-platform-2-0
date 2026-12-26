"""Say afterwards when a balance was run on late commands (judged here on the link reader, logged by the watchdog).

The age is the daemon's `aim_age_ms`: link time since the exposure the target the plate follows answers (its adoption
without a fresh sighting). Ending the balance for it never saves a ball (#2020): every measure that fires under
sustained lateness also fires on balances that kept the ball — on a loaded host the mean age reaches 80 ms and the
plate still answers — and a plate stopped mid-balance only lets the ball roll off. So the rule reports, and does not
end: when the mean age over the last `WIN_S` passes the law's bound (control/loopmargin.py), it says so once. A hand
stream, a script or a move follows the same path however late it is; only a closed loop can be run late."""

from __future__ import annotations

import math
from collections import deque

from host.base.policyhooks import ClosesLoop
from host.rtclient.protocol import Telemetry

WIN_S = 2.0  # s the mean age is read over: healthy and REAL-like runs stay under the bound over it (docs/pitfalls.md)


class CommandAge:
    """The verdict over the modes a runner drives: `judge` on the link reader, `take` on the watchdog (host/served/realhold.py)."""

    def __init__(self) -> None:
        self._mode: object = None
        self._win: deque[tuple[float, float]] = deque()  # (link s, aim age ms) of the last WIN_S of reports
        self._sum = 0.0
        self._said = False  # the verdict for `_mode` is taken: say it once
        self._late: tuple[object, str] | None = None  # the mode spoken of, and why, until the watchdog takes it

    def judge(self, mode: object, snap: Telemetry) -> None:
        if not math.isfinite(t := snap.link_s):
            return
        if mode is not self._mode:  # a new mode starts its own mean
            self._mode, self._win, self._sum, self._said = mode, deque(), 0.0, False
        margin = mode.loop_margin() if isinstance(mode, ClosesLoop) else None
        if margin is None or snap.aim_age_ms is None:
            return
        self._win.append((t, snap.aim_age_ms))
        self._sum += snap.aim_age_ms
        while self._win[0][0] < t - WIN_S:
            self._sum -= self._win.popleft()[1]
        if self._said or t - self._win[0][0] < 0.9 * WIN_S:
            return
        mean, bound = self._sum / len(self._win), margin.max_command_age_s * 1e3
        if mean > bound:
            self._said = True
            self._late = (mode, _why(mean, bound, t - self._win[0][0], snap.stream_expired))

    def take(self, mode: object) -> str | None:
        """The cause to log for `mode`, the one now running, once; None: none. What was found under a mode that has ended since is dropped."""
        late, self._late = self._late, None
        return late[1] if late is not None and late[0] is mode else None


def _why(mean_ms: float, bound_ms: float, span_s: float, expired: bool) -> str:
    age = f"the plate followed commands averaging {mean_ms:.0f} ms old over {span_s:.1f} s, over the {bound_ms:.0f} ms balancing allows"
    if expired:
        return (
            f"{age}: no newer command reached the plate. Late commands are why this balance failed. If it ends like this again, "
            "check the log for what held the host up"
        )
    return (
        f"{age}: the commands were late. If it ends like this again, record it and run bench.ballrun on the recording "
        "to see when the delay grew"
    )
