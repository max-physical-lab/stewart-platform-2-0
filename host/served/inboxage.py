"""What a command that waits in the inbox has lost by waiting (#1122, #1109).

The hub's inbox is bounded by count, not age: when the session thread is starved (the host read the G474 17 s late, 12-14) the commands a page or a
harness kept sending queue up and run after the stall, in order, long after the sender meant them. A command that waits behind another one that
is running is not stale (a certification may take 120 s, and its page is told when it is done); one that waits while NO command runs is: the
thread that takes commands did not get to them, and the machine's own host-silence budget (FW_USB_QUIET) says how long a host may stay silent
before the G474 stops trusting it. `Waiting.idle` is that: the time since the command was queued, less the time commands ran meanwhile.
A start (a move, a script, a trial: not a power action) that waits when a `mode idle` or a Release comes after it is moot, as one a Stop came after is: the host holds, and
the start would only install and be held (`ends`; the one that is certifying is cancelled with it, `queued`).
A command that starts nothing and only ends something (the verb table's `only_ends`) is neither: late, it is still wanted."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from host.base.fwcfg import const
from host.contract import verbs

BOUND = const(
    "USB_QUIET"
)  # s a queued drive command may wait with nothing running before it is refused: the G474's own host-silence budget


KEEP = frozenset({"power"})  # drive types a `mode idle` does not void: an Enable or a Release is not a start


def ends(msg) -> str:
    """ "mode idle" or "release" for a command that ends what the starts before it would begin (the host holds; the drives are let go); "" for any other."""
    if not isinstance(msg, dict):
        return ""
    return (
        "mode idle"
        if (msg.get("type"), msg.get("mode")) == ("mode", "idle")
        else "release"
        if (msg.get("type"), msg.get("action")) == ("power", "release")
        else ""
    )


class Waiting:
    def __init__(self, clock: Callable[[], float] = time.monotonic, bound: float = BOUND) -> None:
        self.clock, self.bound = clock, bound
        self._lock = threading.Lock()
        self._busy = 0.0  # s the command thread has spent running commands, in all
        self._queued: dict[int, tuple[float, float, object]] = {}  # id(msg) → (clock, busy, type) when it was queued
        self._moot: dict[int, str] = {}  # id(msg) → the command that came after it and ended its need (`ends`)

    def queued(self, msg, policy=None, certifying=None) -> None:
        """`msg` is queued now; with `policy`, a `mode idle` or a Release makes the starts queued before it moot, and with `certifying` (the Watch of
        the start certifying now: up to 120 s) cancels it, so the command thread is free for this one and nothing it certified is installed."""
        with self._lock:
            if policy is not None and (why := ends(msg)):
                self._moot.update(
                    {k: why for k, (_, _, kind) in self._queued.items() if kind in policy.drives and kind not in KEEP}
                )
                if certifying is not None:
                    certifying.cancel(f"superseded by {why}")
            self._queued[id(msg)] = (self.clock(), self._busy, msg.get("type") if isinstance(msg, dict) else None)

    def forget(self, msg) -> None:  # dropped before it was taken
        with self._lock:
            self._queued.pop(id(msg), None)
            self._moot.pop(id(msg), None)

    def ran(self, seconds: float) -> None:
        """The command thread spent `seconds` running one command."""
        with self._lock:
            self._busy += seconds

    def idle(self, msg) -> float:
        """Taken now: the seconds it waited with nothing running (0.0 for one never queued here)."""
        with self._lock:
            at = self._queued.pop(id(msg), None)
            return 0.0 if at is None else max(0.0, self.clock() - at[0] - (self._busy - at[1]))

    def refusal(self, msg, policy) -> str:
        """Taken now: why a drive command (`policy.drives`: the types that move the machine) that waited idle past the bound, or that a `mode idle`
        came after (a start), is not run; "" for any other. One that starts nothing and only ends something (verbs.only_ends) is never refused:
        it must run whenever the thread gets to it."""
        wait = self.idle(msg)
        with self._lock:
            moot = self._moot.pop(id(msg), "")
        kind = msg.get("type") if isinstance(msg, dict) else None
        if kind not in policy.drives or verbs.only_ends(msg):
            return ""
        if moot:
            return f"superseded by {moot}: not run"
        return (
            f"waited {wait:.1f} s in the queue with nothing running (more than {self.bound:g} s): not run"
            if wait > self.bound
            else ""
        )

    def timed(self, run: Callable[..., object], *args) -> None:
        """Run one command on the command thread and count its time as running."""
        began = self.clock()
        try:
            run(*args)
        finally:
            self.ran(self.clock() - began)
