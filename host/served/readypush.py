"""host/served/readypush.py: one live's readiness on the pages' wire: its revisions, and the push the frame loop makes.

A page's Balance lock reads hello.readiness (realframe.hello) and then `{type: readiness}` messages. `ReadyPush.push` runs once a
frame (host/served/reallive.py _frames), BEFORE that frame, so a page never sees the frame that shows a change ahead of the document.
A message goes out only when the document's content changed for this live (its revision moved), and is marked sent only once the emit
has taken it.

Nothing here raises into the frame loop. push catches Exception around everything (the report, the emit, the failure's accounting,
its print, the streak notice); a bug in the failure path itself is counted, printed and told the same way by `_last_resort`, whose
body cannot raise. BaseException (SystemExit, KeyboardInterrupt) is not caught on purpose: it ends the thread. None of it counts as
a frame failure.

Threading: push is called only from the frame thread (one call per frame, host/served/reallive.py _frames), so `sent` and the
streak fields need no lock. A second caller would break that, and the revisions (modegate.Revisions) are the locked part.

A failure is printed once per distinct shape: the text with its numbers taken out, so "motor 1 stalled" and "motor 2 stalled" are the
same shape and print once (the first one's numbers are the ones shown). At most SHAPES_MAX shapes are printed for a live, so a text
that varies in its letters cannot grow the stderr without bound: the later ones are counted only. The printed text is capped at MSG_MAX. After READY_FAILS
failures in a row the pages get one `error` message (the Balance lock may be stale): it is sent once per streak, and retried in the
streak until an emit takes it. The `error` frame has no schema entry: like the frame loop's own `error` (host/served/reallive.py
_frames), the page shows its `message` and nothing else reads it."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from hwc.ops import jsonlog
from host.session import modegate

if TYPE_CHECKING:
    from host.base.eventlog import EventLog

_LOG = logging.getLogger("host.served.readypush")
READY_FAILS = 10  # consecutive failures before the pages are told (once per streak)
MSG_MAX = 200  # a printed or sent failure's length cap (characters)
SUFFIX = " (the readiness is not updated; Balance may show its last state)"  # kept whole: the cut is before it
_NUMBERS = re.compile(r"[-+]?\d[\d.e+-]*")  # what varies from call to call in a failure's text (values, indices)
SHAPES_MAX = 16  # the distinct failure shapes printed for one live: beyond it a failure is counted, not printed


def say(msg: str, log: EventLog | None = None) -> None:
    """The failure's log line (hwc.ops.jsonlog). A stream that cannot take it (full, closed, broken in any way) is no reason to stop the
    frames: the reason is recorded in the event log when one is given (`log`), and the frames go on."""
    if sys.stderr is None:  # no stream: no line, and no fallback to stdout
        return
    try:
        jsonlog.event(_LOG, logging.WARNING, "readiness_failed", msg)
    except Exception as e:  # noqa: BLE001 any failure of the stream, RecursionError included: recorded where it can be, else nothing is left to tell
        if log is not None:
            log.add("readiness_print_failed", why=_text(e))


def _text(e: Exception) -> str:
    """`readiness: Type: text`, every step guarded: a hostile exception (a __str__ that raises or returns no str, a str subclass whose
    __format__ raises) is named by its type, or "(no text)". Built by concatenating exact strs, never an f-string."""
    try:
        name = str.__str__(type(e).__name__)
        try:
            detail = str.__str__(str(e))
        except Exception:  # noqa: BLE001 a hostile exception: its text cannot be made
            detail = "(no text)"
        return "readiness: " + name + ": " + detail
    except Exception:  # noqa: BLE001 nothing about the exception may escape the readiness
        return "readiness: (no text)"


class ReadyPush:
    """This live's readiness state: the revisions every stamp goes through (hello, requests, pushes) and the revision last sent."""

    def __init__(self, log: EventLog | None = None) -> None:
        self.log = log  # the live's event log: where a failure the stream cannot take is recorded (`say`)
        self.revs = modegate.Revisions()
        self.sent: int | None = None  # the revision last emitted (frame thread only: see the module docstring)
        self.shapes: set[str] = set()  # the failure shapes printed for this live (at most SHAPES_MAX)
        self.fails = 0  # consecutive failures
        self.told = False  # the pages have the streak's notice (set only once its emit took it)

    def push(
        self, live: Any, out: Callable[[dict], None]
    ) -> None:  # (the live: host/served/reallive.py RealLive, read by modegate)
        try:
            self._push(live, out)
        except Exception as e:  # noqa: BLE001 a bug in the failure path (_failed): counted, printed and told by _last_resort
            self._last_resort(e, out)

    def _push(self, live: Any, out: Callable[[dict], None]) -> None:
        try:
            doc = modegate.report(live, self.revs)
            if doc["rev"] != self.sent:
                out({"type": "readiness", **doc})
                self.sent = doc["rev"]  # only once the emit took it: a failed emit is sent again
            self.fails, self.told = 0, False
        except Exception as e:  # noqa: BLE001 the readiness is the pages' view, not the machine's: told, and the frame goes on
            self._failed(e, out)

    def _failed(self, e: Exception, out: Callable[[dict], None]) -> None:
        self.fails += 1
        full = _text(e)[: MSG_MAX * 8]
        self._print(full)
        self._told(full, out)

    def _last_resort(self, e: Exception, out: Callable[[dict], None]) -> None:
        """The failure path itself raised (a bug in _failed): the same accounting. A failure _failed had already counted before it
        raised is counted again: a bug path, and it only ever makes the streak end sooner. Its own fallback cannot raise."""
        try:
            self.fails += 1
            full = _text(e)[: MSG_MAX * 8]
            self._print(full)
            self._told(full, out)
        except Exception:  # noqa: BLE001 the last of the last: a fixed line, and the frames go on
            say("readiness: (no text)")

    def _print(self, full: str) -> None:
        shape = _NUMBERS.sub("#", full)[:MSG_MAX]
        if shape not in self.shapes and len(self.shapes) < SHAPES_MAX:
            self.shapes.add(shape)
            say(full[:MSG_MAX], self.log)

    def _told(self, full: str, out: Callable[[dict], None]) -> None:
        if self.fails >= READY_FAILS and not self.told:
            try:
                out({"type": "error", "message": full[: MSG_MAX - len(SUFFIX)] + SUFFIX})
            except Exception:  # noqa: BLE001 an emit that fails: not yet told, so the next failure of the streak tries again
                return
            self.told = True
