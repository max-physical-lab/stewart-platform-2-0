"""One controller at a time (host/server.py): the page whose commands drive
the machine.

Every page may watch. The commands that move the machine or change the
session for every page come from one page at a time, the lease's holder: a
page's such command takes the lease when nobody holds it, or when its holder
has sent nothing for LEASE s (a tab left open on another computer does not
lock the machine out), and the lease is let go when its page leaves. Only a
command the session takes (host/gate.py admit: a known command, not refused for
a pause; host/live.py command) takes or renews it: a page sending what the
session refuses cannot hold control, nor lock another page out with it. Some
commands are every page's, whoever holds it (FREE):
- Stop and Release, a Pause, a script's Stop and the disturbances' Stop all:
  any page stops the machine, always; an E-stop is never refused for want of
  the lease (and goes ahead of the queue: host/inbox.py);
- what only answers its own page and changes nothing: the sliders'
  `ranges`, a throw's `preview`.
Another page's command while the lease is held is refused to it, saying
whose it is and since when.
"""

from __future__ import annotations

import time

LEASE = 5.0  # s of its holder's silence after which another page may take it
FREE = {("power", "stop"), ("power", "release"), ("stopScript", None), ("sim", "undisturb"),
        ("ranges", None), ("sim", "preview")}


def _free(msg) -> bool:
    if not isinstance(msg, dict):
        return True  # not a command at all: the session refuses it (host/gate.py admit)
    kind, act = msg.get("type"), msg.get("action")
    if kind == "sim" and act == "pause":
        return msg.get("on") is True  # a Pause stops the machine; a Resume moves it
    try:
        return (kind, act if kind in ("power", "sim") else None) in FREE
    except TypeError:  # unhashable: refused by the session
        return True


class Lease:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.holder = None  # the page that has control, or nobody
        self.last = 0.0  # when its last command came

    def refuses(self, page, msg) -> str | None:
        """Why `page`'s command is refused (another page has control), or None (it may go; `take` once taken)."""
        if _free(msg):
            return None
        now = self.clock()
        if self.holder is None or self.holder == page or now - self.last > LEASE:
            return None
        return (f"another page (#{self.holder}) has control: its last command {now - self.last:.1f} s ago; "
                f"it is yours {LEASE - (now - self.last):.1f} s after its last, or when it closes (Stop and Pause "
                "are every page's)")

    def take(self, page, msg) -> None:
        """`page`'s command, let through by `refuses`, was taken by the session: the lease is its now."""
        if not _free(msg):
            self.holder, self.last = page, self.clock()

    def leave(self, page) -> None:
        if self.holder == page:
            self.holder = None
