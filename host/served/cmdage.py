"""End a balance on persistent late feedback, even while the host loop is blocked.

The link reader gets the age of the target actually followed, from its exposure (adoption for a pose without feedback).
The tick samples between telemetry frames matter: 50 Hz can see only fresh targets in a stream renewed every 40 ms.
A hand stream, move or script follows the same path however late it is. Only a closed loop can feed its own swing.
"""

from __future__ import annotations

import math

from host.base.policyhooks import ClosesLoop
from host.rtclient.protocol import TapeSample, Telemetry
from host.session.scriptrun import POSE_TTL_S

# At the exposure budget the longest late stretch on the healthy replays was 0.72 s (#2020).
# The next 50 ms step still leaves time before the first rail at 0.875 s in the spacing sweep.
WAIT_S = 0.75


class CommandAge:
    """The rule over the modes a runner drives: `ticks` and `judge` on the link reader, `take` on the watchdog."""

    def __init__(self) -> None:
        self._mode: object = None
        self._frame_s = -math.inf
        self._peak_ms = 0.0
        self._since: float | None = None
        self._last_over = -math.inf
        self._fresh = False
        self._late: tuple[object, str] | None = None

    def ticks(self, samples: list[TapeSample]) -> None:
        """Peak between reports. Tape can arrive behind telemetry when the IPC queue backs up."""
        for sample in samples:
            if sample.link_s > self._frame_s and sample.aim_age_ms > self._peak_ms:
                self._peak_ms = sample.aim_age_ms

    def judge(self, mode: object, snap: Telemetry) -> None:
        if not math.isfinite(t := snap.link_s):
            return
        peak, self._peak_ms, self._frame_s = self._peak_ms, 0.0, t
        margin = mode.loop_margin() if isinstance(mode, ClosesLoop) else None
        if mode is not self._mode or margin is None or snap.aim_age_ms is None:
            self._mode, self._since, peak = mode, None, 0.0
        if margin is None or snap.aim_age_ms is None:
            return
        age = max(peak, snap.aim_age_ms)
        bound = margin.max_command_age_s * 1e3
        if age <= bound:
            self._fresh = True
            return
        # A single renewal can hide a peak. Only a gap with fresh reports shows recovery, never missing telemetry.
        if self._since is None or (self._fresh and t - self._last_over > POSE_TTL_S):
            self._since = t
        self._fresh, self._last_over = False, t
        if (span := t - self._since) > WAIT_S:
            self._late = (mode, _why(age, bound, span, snap.stream_expired))

    def take(self, mode: object) -> str | None:
        """Why `mode`, the one now running, is to end, once. Drop a verdict on a mode that has ended since."""
        late, self._late = self._late, None
        return late[1] if late is not None and late[0] is mode else None


def _why(age_ms: float, bound_ms: float, span_s: float, expired: bool) -> str:
    age = f"the plate followed a command {age_ms:.0f} ms old. Targets exceeded the {bound_ms:.0f} ms balance budget over {span_s:.1f} s"
    if expired:
        return (
            f"{age}: no newer command reached the plate. Put the ball back and balance again. If it ends like this again, "
            "check the log for what held the host up"
        )
    return (
        f"{age} despite renewals. Check the delay from exposure to the plate. Put the ball back and balance again. If it ends like this "
        "again, record it and run bench.ballrun on the recording to see when the delay grew"
    )
