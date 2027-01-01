"""What a command that waits in the inbox has lost by waiting (#1122, #1109).

The hub's inbox is bounded by count, not age: when the session thread is starved (the host read the G474 17 s late, 12-14) the commands a page or a
harness kept sending queue up and run after the stall, in order, long after the sender meant them. A command that waits behind another one that
is running is not stale (a certification may take 120 s, and its page is told when it is done); one that waits while NO command runs is: the
thread that takes commands did not get to them, and the machine's own host-silence budget (FW_USB_QUIET) says how long a host may stay silent
before the G474 stops trusting it. `Waiting.idle` is that: the time since the command was queued, less the time commands ran meanwhile.
A command that starts nothing and only ends something (the verb table's `only_ends`) is not: late, it is still wanted."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from host.base.fwcfg import const
from host.contract.verbtable import VERBS as verbs

BOUND = const(
    "USB_QUIET"
)  # s a queued drive command may wait with nothing running before it is refused: the G474's own host-silence budget


class Waiting:
    def __init__(self, clock: Callable[[], float] = time.monotonic, bound: float = BOUND) -> None:
        self.clock, self.bound = clock, bound
        self._lock = threading.Lock()
        self._busy = 0.0  # s the command thread has spent running commands, in all
        self._queued: dict[int, tuple[float, float]] = {}  # id(msg) → (clock, busy) when it was queued

    def queued(self, msg) -> None:
        with self._lock:
            self._queued[id(msg)] = (self.clock(), self._busy)

    def forget(self, msg) -> None:  # dropped before it was taken
        with self._lock:
            self._queued.pop(id(msg), None)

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
        """Taken now: why a drive command (`policy.drives`: the types that move the machine) that waited idle past the bound is not run; "" for any
        other. One that starts nothing and only ends something (verbs.only_ends) is never refused: it must run whenever the thread gets to it."""
        wait = self.idle(msg)
        kind = msg.get("type") if isinstance(msg, dict) else None
        if kind not in policy.drives or verbs.only_ends(msg):
            return ""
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
