"""The one refusal (one implementation per role). A request the machine, a page's question or a command will not carry out; the
message is the one the page shows. Optional: `code` (a power verdict's stable code: host/safety/powerrules.py, hello.powerWords) and `re` (the refused
command's type, as a client reads a server's refusal: host/client/api.py; a command's refusal carries its code and job to that client:
host/served/reallive.py run_command), `job` (the refused Move's id in the job journal), `detail` (what the raiser has and the message leaves out, for a
log). A ValueError: a command dispatch's refusal (host/served/realcmd.py run)."""

from __future__ import annotations

import math
from typing import Any, TypeGuard

# a start refused because the setpoint it is certified from did not stand (host/served/realsession.py wait_still, and the check at its install that looks at it
# again): for the moment, not for the move itself, so a recorder asks again (host/analysis/recdrive.py)
SETPOINT_MOVED = "setpoint_moved"
LOOK_STALE = "look_stale"  # no watch has agreed lately that the encoders are right; the refusal asks for a look (host/calrun/consistency.py)
HOST_STALLED = "host_stalled"  # the host stalled a moment ago (host/cal/zerogate.py stalled)
START_UNDER_WAY = "start_under_way"  # another start is being certified (host/safety/certify.py certifying)
JOURNAL_LATE = "journal_late"  # the job journal's disk did not take the intent in time (host/served/jobs.py intent)
HOLD_ENDED = (
    "hold_ended"  # the bench hold a start was sent under ended before its install (host/session/leasing.py watch_hold)
)
CAL_LATE = (
    "cal_late"  # the realtime daemon has yet to confirm the crank zeros it was told (host/served/orders.py cal_late)
)
# the refusals that pass by themselves: the same request may go a while later with nobody doing anything (host/served/idlepark.py asks again)
PASSING = frozenset({SETPOINT_MOVED, LOOK_STALE, HOST_STALLED, START_UNDER_WAY, JOURNAL_LATE, HOLD_ENDED, CAL_LATE})


class Reason(str):
    """Why something is refused, in words, for a check that answers with them (None: not refused); `code`: what the refusal raised on it carries."""

    code: str

    def __new__(cls, words: str, code: str) -> Reason:
        reason = super().__new__(cls, words)
        reason.code = code
        return reason


class Refused(ValueError):
    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        re: str | None = None,
        job: str | None = None,
        detail: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.re = re
        self.job = job
        self.detail = detail


def refused_for(what: str, why: str) -> Refused:
    """The refusal of `what` for a check's answer `why`, with its code when it has one (Reason)."""
    return Refused(f"{what}: {why}", code=why.code if isinstance(why, Reason) else None)


def is_number(x: object) -> TypeGuard[int | float]:
    """A JSON number a message may carry: int or float, finite, not a bool (what a refusal checks before reading one)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_int(x: object) -> TypeGuard[int]:
    """A JSON integer a message may carry: an int that is not a bool."""
    return isinstance(x, int) and not isinstance(x, bool)
