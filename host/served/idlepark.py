"""The end of work on the served machine (user, 2026-12-14): it holds where it is, and when nothing has used it for a while it parks (host/served/realpark.py:
the certified way to PARK_POSE, every leg's theta 79.8 deg, then the drives released). A run's end, a page's leaving and a bench hold let go all end in the hold;
none of them releases.

The wait is PARK_AFTER s, or what `park --after S` said (for the wait under way, or the next one when said while something runs). It is counted while the drives are
on and the host holds with nothing under way; any motion starts it anew. The machine does not park by itself (frame `park.why_not`) with its pose unknown or a guard
tripped, after a Stop that left it on (`power stop` then `power enable` counts again), after a bench hold ran out with its holder gone (#953: a fault), or once a park was refused. A fault holds power: the machine is not `on`
then, so nothing is counted."""

from __future__ import annotations

import threading
import time

from host.base.rigdata import PLATFORM
from host.session.host import Hold
from . import realpark

# s. DERIVED, NOT MEASURED: nothing reads a drive's current or temperature (no CAN command in the SERVO42D, no sensor on the G474).
# An ordinary hold: in SR_vFOC the current follows the load, the set 3 A is only its cap (the manual's mode table). Gravity is 0.30 N·m a crank at home (0.09 at
# park; host/rules/dynamics.py), the gearbox's friction <= 0.35 (hw/params.py HOLD), so a motor holds at most 0.65/16 = 0.041 N·m = 0.21 A at Kt 0.19
# (hw/motor_dq.py), R·I² = 0.07 W; six motors 0.43 W = 0.43 Wh per hour held. Heat sets no limit there.
# The one bound is the guard case, the drive putting its whole 3 A into a motor: R·I² = 1.575·9 = 14.2 W, with no cooling at all the rise is P·t/C, and C is about
# 0.28 kg · 460 J/(kg·K) = 129 J/K (the 40 mm NEMA17 datasheets' mass, not in this repo): their rated 80 K is reached after 727 s. 600 s stays under it (66 K).
# A printed mount would soften before that; only a thermometer on a motor after a long hold says which case is real.
PARK_AFTER = 600.0


class IdlePark:
    def __init__(self, live):
        self.live = live
        self.since: float | None = None  # when the wait under way began (monotonic); None: in use, or off
        self.after: float | None = None  # `park --after`: this wait's length
        self.pinned: str | None = None  # why this hold is not to be parked by itself
        self._stops = 0  # the Stop count when the machine was last off, set to work or given `after`: a Stop since pins the hold
        self._busy = False
        self.worker: threading.Thread | None = None

    def say(self, after: float) -> None:
        """`park --after S`: S s from now, or from the end of what runs."""
        self.after, self.pinned, self._stops = after, None, self.live.stops.epoch
        if self.since is not None:
            self.since = time.monotonic()

    def pin(self, why: str) -> None:
        self.pinned, self.after = why, None

    def taken(self, epoch: int) -> None:
        """`power enable`, admitted at Stop count `epoch`: the machine is taken again by hand, and nothing before it pins the hold. Said by the verb: the
        watchdog's passes are 50 ms apart and a `power stop`, `power enable` pair can fall between two."""
        if self._stops != epoch:
            self.after = None
        self._stops, self.pinned = epoch, None

    def _wait(self) -> float:
        return PARK_AFTER if self.after is None else self.after

    def _why_not(self, s) -> str | None:
        if self.pinned:
            return self.pinned
        if s.host.lost:
            return f"the pose is unknown: {s.host.lost}"
        if s.runner.tripped:
            return f"a guard tripped: {s.runner.tripped}"
        if self.live.stops.epoch != self._stops:  # (nothing moves on its own after a Stop; `park --after`, said since, is an order)
            return "held after a Stop"
        return None

    def view(self, s) -> dict | None:
        """The frame's `park`: {in_s, after_s} of a hold that is waiting, {why_not} of one that is not to be parked, {after_s} said for the next; None: nothing."""
        if self.since is None:
            return None if self.after is None else {"after_s": self.after}
        if why := self._why_not(s):
            return {"why_not": why}
        return {"in_s": round(max(0.0, self._wait() - (time.monotonic() - self.since))), "after_s": self._wait()}

    def _in_use(self, host) -> bool:
        """A motion, a trial, a recording or a certification is under way (a calibration board record holds still while it works)."""
        live = self.live
        board = live.board is not None and live.board._thread is not None and live.board._thread.is_alive()
        return not isinstance(host.mode, Hold) or live.trials.trial is not None or live.recs.recording is not None or live.planning is not None or board

    def watch(self) -> None:
        """One pass of the watchdog (host/served/realhold.py): count the wait, and park when it is over."""
        live = self.live
        if live.rig_kind != PLATFORM:  # (PARK_POSE is the platform's)
            return
        s = live.snapshot()[0]
        with s.runner.lock:
            if self.after is not None and self._stops != live.stops.epoch:
                self.after = None
            if s.host.power != "on" or s.machine.status().fault:
                self.since = self.after = self.pinned = None
                self._stops, self._busy = live.stops.epoch, False
                return
            if self._in_use(s.host):
                if self.since is not None:  # (the wait `after` was for is over; said while something runs, it is the next one's)
                    self.since = self.after = None
                if not self._busy:  # (once, as the work begins: a Stop that ends it must not be taken for one before it)
                    self._busy, self._stops = True, live.stops.epoch
                self.pinned = None
                return
            self._busy = False
            now = time.monotonic()
            if self.since is None:
                self.since = now
            if self._why_not(s) or now - self.since < self._wait() or (self.worker is not None and self.worker.is_alive()):
                return
            s.log.add("idle_park", after_s=self._wait())
            self.since = self.after = None
        self.worker = threading.Thread(target=live.end.guarded(self._park, "idle-park"), name="idle-park", daemon=True)
        self.worker.start()  # (its own thread: the certification takes seconds at worst, and the watchdog's passes must go on)

    def _park(self) -> None:
        try:
            realpark.start(self.live, None, {})
        except Exception as e:  # noqa: BLE001 refused (unchecked zeros, no certified way, a Stop meanwhile): the machine stays held, and says why
            self.pin(f"park refused: {e}")
            self.live.snapshot()[0].log.add("park_refused", why=str(e))


def park(live, page, msg: dict) -> None:
    """The verb: {type: park} parks now; {after: S} only says how long this hold, or the next, waits (nothing moves)."""
    if (after := msg.get("after")) is None:
        realpark.start(live, page, msg)
    elif "speed" in msg or "dry" in msg:
        raise ValueError("park: `after` only sets the wait; it takes no speed and no dry")
    else:
        live.idle.say(float(after))
