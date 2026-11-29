"""The served machine's drive (host/reallive.py): a mode a page started runs on the host under that page's lease; `hold` puts the host at its
setpoint (never a Release); `_watch` is the watchdog thread that holds the host when the page that started a mode no longer leads (it left,
or another page took the lease). The hold and the drive take the session's runner lock; the recording tap is attached and detached under it.
A mixin: RealLive owns the state (started_by, recording, completed, ...)."""

from __future__ import annotations

import numpy as np

from collections.abc import Callable
from typing import Any

from . import realmove, realrecord, realscripts
from .host import Hold
from .realsession import Session

WATCH_HZ = 20


class Drive:
    # the state RealLive owns (declared for the type checker; set in RealLive.__init__)
    session: Session
    lease: Any
    started_by: Any
    recording: realrecord.Recording | None
    completed: float
    _stop: Any
    _stop_epoch: int
    _out: Callable[[dict], None]

    def drive(self, page, mode, recording: realrecord.Recording | None = None, since=None, epoch: int | None = None) -> None:
        """A mode the page `page` started (a script): the host's from now, under that page's lease; `recording` taps the host from the same tick.
        `since` (a certified start: the setpoint it was certified from) has what the certification (up to 2·policy.CERTIFY_S s) assumed looked at again
        under the tick's lock, ValueError if not: the machine still on, the lease still the page's, no script running, the setpoint where it was;
        `epoch` (the Stop count taken before certifying): no Stop since, even one followed by an Enable (DV6)."""
        with self.session.runner.lock:
            h = self.session.host
            if epoch is not None and epoch != self._stop_epoch:
                raise ValueError("not run: a Stop came while it was certified")
            if since is not None:
                self.session.require_on()
                if page is not None and self.lease.holder != page:
                    raise ValueError("not run: the lease moved on while it was certified")
                if isinstance(h.mode, realscripts.Run) or not np.allclose(h.setpoint, since):
                    raise ValueError("not run: the machine moved while it was certified")
            if recording is not None:
                recording.attach(h, self.session.machine, self.session.runner)
            h.mode, self.started_by, self.recording = mode, page, recording

    def hold(self, why: str | None = None, keep_label: bool = False) -> None:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `keep_label`:
        the mode's label stays (a script or move that ended, or was stopped: still Script or Move, D9), else idle."""
        s = self.session
        with s.runner.lock:
            m = s.host.mode
            done = isinstance(m, realscripts.Run) and m.over(s.host.t)
            if done and isinstance(m, realscripts.Run):
                self.completed = max(self.completed, m.scale)
            s.host.mode, self.started_by = Hold(s.host.setpoint), None
            rec, self.recording = self.recording, None
            if rec is not None:
                rec.detach()  # (under the tick's lock: no tick is half through the tap)
        if not keep_label:
            s.mode = "hold"
        if rec is not None:
            realrecord.save_soon(self, rec, "done" if done else why or "stopped")
        if why is not None:
            s.log.add("watchdog_hold", why=why)
            self._out({"type": "error", "message": f"holding: {why}"})

    def _watch(self) -> None:
        h = self.session.host
        while not self._stop.wait(1 / WATCH_HZ):
            try:
                with self.session.runner.lock:
                    by = self.started_by
                    lost = by is not None and self.lease.holder != by and not isinstance(h.mode, Hold)
                    m = h.mode
                    running = isinstance(m, (realscripts.Run, realmove.Go))
                    over = (running and m.over(h.t)) or (self.recording is not None and not running)  # (or the host dropped it: the machine left `on`)
                if lost:
                    self.hold(f"page #{by} no longer leads (the lease is {self.lease.holder})")
                elif over:  # a script that has run its length: held at home, the recording (if any) written
                    self.hold(keep_label=True)
            except Exception as e:  # the check failed: the safe side, a Hold, and told; the thread goes on
                self._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
                self.hold(f"the watchdog failed ({type(e).__name__}): holding")
