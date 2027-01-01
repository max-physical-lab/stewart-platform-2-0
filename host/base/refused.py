"""This machine's refusal codes (the one refusal itself is hwc.serve.refused: Refused, Reason, HOLD_ENDED)."""

from __future__ import annotations

from hwc.serve.refused import HOLD_ENDED

# a start refused because the setpoint it is certified from did not stand (host/served/realsession.py wait_still, and the check at its install that looks at it
# again): for the moment, not for the move itself, so a recorder asks again (host/analysis/recdrive.py)
SETPOINT_MOVED = "setpoint_moved"
LOOK_STALE = "look_stale"  # no watch has agreed lately that the encoders are right; the refusal asks for a look (host/calrun/consistency.py)
HOST_STALLED = "host_stalled"  # the host stalled a moment ago (host/cal/zerogate.py stalled)
START_UNDER_WAY = "start_under_way"  # another start is being certified (host/safety/certify.py certifying)
JOURNAL_LATE = "journal_late"  # the job journal's disk did not take the intent in time (host/served/jobs.py intent)
CAL_LATE = (
    "cal_late"  # the realtime daemon has yet to confirm the crank zeros it was told (host/served/orders.py cal_late)
)
# the refusals that pass by themselves: the same request may go a while later with nobody doing anything (host/served/idlepark.py asks again)
PASSING = frozenset({SETPOINT_MOVED, LOOK_STALE, HOST_STALLED, START_UNDER_WAY, JOURNAL_LATE, HOLD_ENDED, CAL_LATE})
