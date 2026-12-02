"""host/served/readypush.py: one live's readiness on the pages' wire: its revisions, and the push the frame loop makes.

A page's Balance lock reads hello.readiness (realframe.hello) and then `{type: readiness}` messages. `ReadyPush.push` runs once a
frame (host/served/reallive.py _frames), BEFORE that frame, so a page never sees the frame that shows a change ahead of the document.
A message goes out only when the document's content changed for this live (its revision moved), and is marked sent only once the emit
has taken it. Nothing in here raises: a document that cannot be made, or an emit that fails, is printed once per distinct failure and
the document is sent again when it can be; the frames go on, and none of it counts as a frame failure."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from host.session import modegate


class ReadyPush:
    """This live's readiness state: the revisions every stamp goes through (hello, requests, pushes) and the revision last sent."""

    def __init__(self) -> None:
        self.revs = modegate.Revisions()
        self.sent: int | None = None  # the revision last emitted (written by the frame thread only)
        self.err: str | None = None  # the last failure printed (once per distinct failure)

    def push(self, live: Any, out: Callable[[dict], None]) -> None:  # (the live: host/served/reallive.py RealLive, read by modegate)
        try:
            doc = modegate.report(live, self.revs)
            if doc["rev"] != self.sent:
                out({"type": "readiness", **doc})
                self.sent = doc["rev"]  # only once the emit took it: a failed emit is sent again
            self.err = None
        except Exception as e:  # noqa: BLE001 the readiness is the pages' view, not the machine's: printed once, and the frame goes on
            msg = f"readiness: {type(e).__name__}: {e}"
            if msg != self.err:
                self.err = msg
                print(msg, file=sys.stderr, flush=True)
