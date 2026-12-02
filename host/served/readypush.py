"""host/served/readypush.py: one live's readiness on the pages' wire: its revisions, and the push the frame loop makes.

A page's Balance lock reads hello.readiness (realframe.hello) and then `{type: readiness}` messages. `ReadyPush.push` runs once a
frame (host/served/reallive.py _frames), BEFORE that frame, so a page never sees the frame that shows a change ahead of the document.
A message goes out only when the document's content changed for this live (its revision moved), and is marked sent only once the emit
has taken it. Nothing in here raises: a document that cannot be made, an emit that fails, or a stderr that cannot be written is
handled here, and the frames go on; none of it counts as a frame failure. A failure is printed once per distinct shape (numbers taken
out) and capped; after READY_FAILS failures in a row the pages get one error message, since their Balance lock may now be stale."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from typing import Any

from host.session import modegate

READY_FAILS = 10  # consecutive failures before the pages are told (once per streak)
MSG_MAX = 200  # a printed or sent failure's length cap (characters)
_NUMBERS = re.compile(r"[-+]?\d[\d.e+-]*")  # what varies from call to call in a failure's text (values, indices)


def _say(msg: str) -> None:
    """The failure's print. A stderr that cannot be written (full, closed) is no reason to stop the frames: it is dropped."""
    try:
        print(msg, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


class ReadyPush:
    """This live's readiness state: the revisions every stamp goes through (hello, requests, pushes) and the revision last sent."""

    def __init__(self) -> None:
        self.revs = modegate.Revisions()
        self.sent: int | None = None  # the revision last emitted (written by the frame thread only)
        self.err: str | None = None  # the shape of the last failure printed (its numbers taken out); None after a success
        self.fails = 0  # consecutive failures

    def push(self, live: Any, out: Callable[[dict], None]) -> None:  # (the live: host/served/reallive.py RealLive, read by modegate)
        try:
            doc = modegate.report(live, self.revs)
            if doc["rev"] != self.sent:
                out({"type": "readiness", **doc})
                self.sent = doc["rev"]  # only once the emit took it: a failed emit is sent again
            self.fails, self.err = 0, None
        except Exception as e:  # noqa: BLE001 the readiness is the pages' view, not the machine's: told, and the frame goes on
            self._failed(e, out)

    def _failed(self, e: Exception, out: Callable[[dict], None]) -> None:
        self.fails += 1
        full = f"readiness: {type(e).__name__}: {e}"  # (the shape is taken from all of it: a cap would make its tail depend on the digits)
        shape = _NUMBERS.sub("#", full)
        if shape != self.err:
            self.err = shape
            _say(full[:MSG_MAX])
        if self.fails == READY_FAILS:  # once per streak: the pages' Balance lock may be stale from here on
            text = f"{full} (the readiness is not updated; Balance may show its last state)"[:MSG_MAX]
            try:
                out({"type": "error", "message": text})
            except Exception:  # noqa: BLE001 an emit that fails is said on stderr, and the frames go on
                _say(text)
