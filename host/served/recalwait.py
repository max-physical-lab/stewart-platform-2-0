"""The waits of one recalibration job (host/served/recalibrate.py) and what ends it: every wait looks for the session's end and for the Stop or
cancel of the job's Work, and ends the job with an `End`."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from hwc.serve.control.work import Work
from hwc.serve.refused import Refused
from host.cal import zerogate
from host.calrun import consistency

PASSING_S = max(
    consistency.FRESH_S, zerogate.STALL_HOLD_S
)  # s: a move refused for a passing reason is asked again this long at most (the longest such refusal's own bound: a host stall's hold)
POLL_S = 0.05


class End(Exception):
    def __init__(self, code: str, why: str):
        super().__init__(why)
        self.code = code


class Wait:
    """`session`: the session the job was started on. `work`: the command's that started it (RealLive.work)."""

    def __init__(self, live: Any, session: Any, work: Work | None):
        self.live, self._session, self._work = live, session, work

    def again(self, attempt: Callable[[], Any], codes, bound_s: float) -> Any:
        """`attempt`'s answer, asked again while it is refused with a code in `codes` (a refusal that passes by itself), at most `bound_s` s: between
        tries `check` ends the job at once on a Stop or its cancel, as it does everywhere."""
        end = time.monotonic() + bound_s
        while True:
            self.check()
            try:
                return attempt()
            except Refused as e:
                if e.code not in codes or time.monotonic() > end:
                    raise
            time.sleep(POLL_S)

    def check(self) -> None:
        live = self.live
        if live.session is not self._session or live.closed:
            raise End("disconnected", "the session ended")
        if self._work is not None and (over := self._work.over) is not None:
            raise End("stopped", over[0])

    def until(self, done, limit: float, code: str, why: str | Callable[[], str]) -> None:
        end = time.monotonic() + limit
        while True:
            self.check()
            if done():
                self.check()  # (what ended the wait may be what ended the job: the hold that a Stop, or the bench hold's end, puts in)
                return
            if time.monotonic() > end:
                raise End(code, why if isinstance(why, str) else why())
            time.sleep(POLL_S)
