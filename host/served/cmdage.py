"""The age of the command the plate is following, judged while a loop is closed through it (host/session/modes.py Balance).

The age is the daemon's (rtcore sp2-core `TickOutput::aim_age_s`, the telemetry's `aim_age_ms`): the time since the target the plate is moving to
came in. In a balance's certified cone that is the newest target (rtcore sp2-core engine/region.rs), at most 9 ms old at 120 Hz. The age grows while
the plate brakes to stay in the cone, where it cannot keep up with the targets off it, and when no new target comes. What it means depends on who
sends them:

- A Balance answers what the ball did with its last commands. Past the loop's delay margin it answers too late and feeds the swing it should stop
  (REAL 2026-12-24: commands up to 2 s old, the ball lost twice, and nothing said so). It is ended here, once the age has stayed past the margin for
  SWING of the loop's turn (control/loopmargin.py).
- A hand's stream, a script or a move is the same path however late the plate is in it: the age says how far behind it is, and is no fault.

The age is judged on every telemetry frame, by the link's reader, so it is judged too while the host's own loop is held up."""

from __future__ import annotations

import math

from host.base.policyhooks import ClosesLoop
from host.rtclient.protocol import Telemetry

# Half a turn is the ball's way from one end of its swing to the other: one whole answer that came too late. For the law of 2026-12-24 it is
# 0.56 s, for one that tilts as fast as a crank may turn 0.50 s.
# The balances that lost the ball that day were past the margin for 1.3 s and more before it reached the rim. Those that go well are past it for
# 0.32 s at most where the plate follows its targets one by one, and for 0.17 s while it is nudged off the cone (tests/fixtures/command_age_1224.json).
SWING = 0.5


class CommandAge:
    """The rule over the modes a runner drives: `judge` on the link's reader, `take` on the watchdog (host/served/realhold.py)."""

    def __init__(self) -> None:
        self._mode: object = None  # the mode the age is past the margin under
        self._since: float | None = None  # and since when, link s (None: it is not)
        self._late: tuple[object, str] | None = None  # the mode to be ended, and why, until the watchdog takes it

    def judge(self, mode: object, snap: Telemetry) -> None:
        margin = mode.loop_margin() if isinstance(mode, ClosesLoop) else None
        if margin is None or snap.aim_age_ms is None or snap.aim_age_ms <= margin.max_command_age_s * 1e3:
            self._since = None
            return
        # a frame of unknown time (the daemon's clock file unreadable) neither ends the span nor lengthens it
        if not math.isfinite(snap.link_s):
            return
        if self._since is None or mode is not self._mode:
            self._mode, self._since = mode, snap.link_s
        elif (span := snap.link_s - self._since) > SWING * margin.period_s:
            self._late = (mode, _why(snap, margin.max_command_age_s * 1e3, span))

    def take(self, mode: object) -> str | None:
        """Why `mode`, the one now running, is to end, once; None: it is not. What was found under a mode that has ended since is dropped."""
        late, self._late = self._late, None
        return late[1] if late is not None and late[0] is mode else None


def _why(snap: Telemetry, bound_ms: float, span_s: float) -> str:
    age = f"the plate was following a command {snap.aim_age_ms:.0f} ms old, and for {span_s:.1f} s more than the {bound_ms:.0f} ms balancing allows"
    if snap.stream_expired:
        return (
            f"{age}: no newer command reached the plate. Put the ball back and balance again; if it ends like this again, the log around this "
            "time shows what held the host up"
        )
    return (
        f"{age}: newer commands had come and the plate had not caught up with them. Put the ball back and balance again; if it ends like this "
        "again, record it and run bench.ballrun on the recording: its lag line shows when the plate fell behind"
    )
