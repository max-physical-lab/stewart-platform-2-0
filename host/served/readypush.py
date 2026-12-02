"""host/served/readypush.py: one live's readiness on the pages' wire: its revisions, and the push the frame loop makes.

A page's Balance lock reads hello.readiness (realframe.hello) and then `{type: readiness}` messages. `ReadyPush.push` runs once a
frame (host/served/reallive.py _frames), BEFORE that frame, so a page never sees the frame that shows a change ahead of the document.
A message goes out only when the document's content changed for this live (its revision moved), and is marked sent only once the emit
has taken it.

Nothing here raises into the frame loop: push is a last-resort guard around everything (the report, the emit, the failure's text and
print, the streak notice), so a hostile exception (its __str__ raising), a stderr that cannot be written, or an emit that fails are all
handled here, and the frames go on. None of it counts as a frame failure.

A failure is printed once per distinct shape: the text with its numbers taken out, so "motor 1 stalled" and "motor 2 stalled" are the
same shape and print once (the first one's numbers are the ones shown). The printed text is capped at MSG_MAX. After READY_FAILS
failures in a row the pages get one `error` message (the Balance lock may be stale): it is sent once per streak, and retried in the
streak until an emit takes it. The `error` frame has no schema entry: like the frame loop's own `error` (host/served/reallive.py
_frames), the page shows its `message` and nothing else reads it."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from typing import Any

from host.session import modegate

READY_FAILS = 10  # consecutive failures before the pages are told (once per streak)
MSG_MAX = 200  # a printed or sent failure's length cap (characters)
SUFFIX = " (the readiness is not updated; Balance may show its last state)"  # kept whole: the cut is before it
_NUMBERS = re.compile(r"[-+]?\d[\d.e+-]*")  # what varies from call to call in a failure's text (values, indices)


def _say(msg: str) -> None:
    """The failure's print. A stderr that cannot take it (full, closed, broken in any way) is no reason to stop the frames: dropped."""
    try:
        print(msg, file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 any failure of the stream, RecursionError included
        pass


def _text(e: Exception) -> str:
    """`readiness: Type: text`, the text guarded: an exception whose __str__ raises is named by its type alone."""
    try:
        detail = str(e)
    except Exception:  # noqa: BLE001 a hostile exception: its text cannot be made
        detail = "(no text)"
    return f"readiness: {type(e).__name__}: {detail}"


class ReadyPush:
    """This live's readiness state: the revisions every stamp goes through (hello, requests, pushes) and the revision last sent."""

    def __init__(self) -> None:
        self.revs = modegate.Revisions()
        self.sent: int | None = None  # the revision last emitted (written by the frame thread only)
        self.err: str | None = None  # the shape of the last failure printed (its numbers taken out); None after a success
        self.fails = 0  # consecutive failures
        self.told = False  # the pages have the streak's notice (set only once its emit took it)

    def push(self, live: Any, out: Callable[[dict], None]) -> None:  # (the live: host/served/reallive.py RealLive, read by modegate)
        try:
            self._push(live, out)
        except Exception:  # noqa: BLE001 last resort: nothing from the readiness reaches the frame loop
            pass

    def _push(self, live: Any, out: Callable[[dict], None]) -> None:
        try:
            doc = modegate.report(live, self.revs)
            if doc["rev"] != self.sent:
                out({"type": "readiness", **doc})
                self.sent = doc["rev"]  # only once the emit took it: a failed emit is sent again
            self.fails, self.err, self.told = 0, None, False
        except Exception as e:  # noqa: BLE001 the readiness is the pages' view, not the machine's: told, and the frame goes on
            self._failed(e, out)

    def _failed(self, e: Exception, out: Callable[[dict], None]) -> None:
        self.fails += 1
        full = _text(e)
        shape = _NUMBERS.sub("#", full)
        if shape != self.err:
            self.err = shape
            _say(full[:MSG_MAX])
        if self.fails >= READY_FAILS and not self.told:
            out({"type": "error", "message": full[:MSG_MAX - len(SUFFIX)] + SUFFIX})
            self.told = True
