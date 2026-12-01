"""The served machine's drive (host/served/reallive.py): a mode a page started runs on the host under that page's lease; `hold` puts the host at its
setpoint (never a Release); `_watch` is the watchdog thread that holds the host when the page that started a mode no longer leads (it left,
or another page took the lease). The hold and the drive take the session's runner lock; the recording tap is attached and detached under it.
A mixin: RealLive owns the state (started_by, recording, completed, ...)."""

from __future__ import annotations

import numpy as np

from collections.abc import Callable
from typing import Any

from . import realmove, realrecord
from ..scriptrun import ScriptRun
from ..host import Hold
from .realsession import Session

WATCH_HZ = 20


class Drive:
    # the state RealLive owns (declared for the type checker; set in RealLive.__init__)
    session: Session
    spec: Any  # the machine's spec (its kind names the ladder's file)
    lease: Any
    started_by: Any
    recording: realrecord.ServedRecording | None
    trial: Any  # the running trial (host/safety/trialmeter.py Trial) or None; meter: its Meter; trial_sig/trial_mark: the ladder signature and the runner's mark
    meter: Any
    trial_sig: str
    trial_mark: Any
    hold_tap: Any  # a level hold's record (host/tapes/holdtap.py), or None
    completed: float
    _stop: Any
    _stop_epoch: int
    _out: Callable[[dict], None]
    _finishing: Any = None  # the page that left while its certified move or script ran on to its end (logged once), or None

    def drive(self, page, mode, recording: realrecord.ServedRecording | None = None, since=None, epoch: int | None = None) -> None:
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
                if isinstance(h.mode, ScriptRun) or not np.allclose(h.setpoint, since):
                    raise ValueError("not run: the machine moved while it was certified")
            if recording is not None:
                recording.attach(h, self.session.machine, self.session.runner)
            h.mode, self.started_by, self.recording = mode, page, recording

    def start_trial(self, page, p, rec, sig: str) -> None:
        """A real trial the page `page` started (host/served/realmodes.py start, after the session's Balance is installed): its clock from now,
        its meter, and its recording (`rec`, made by the caller so a bad name is refused before anything moves), tapped from the same tick."""
        from . import realmodes  # realmodes calls this: loaded after it
        from ..tapes.holdtap import HoldTap
        from ..safety.trialmeter import Meter, Trial

        s = self.session
        req = p.request
        with s.runner.lock:
            h = s.host
            tr = Trial(req.mode, p.stage, p.tier, p.scale, h.t, req.secs, req.record)
            plant = s.ready()[0]
            self.trial, self.meter = tr, Meter(tr, plant.home, realmodes.plate_radius_mm(plant))
            self.trial_sig, self.trial_mark, self.started_by = sig, s.runner.mark(), page
            if rec is not None:
                rec.attach(h, s.machine, s.runner)
            self.recording = rec
            self.hold_tap = HoldTap().attach(h) if tr.record is not None and tr.record.startswith("hold_") else None

    def hold(self, why: str | None = None, keep_label: bool = False) -> None:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `keep_label`:
        the mode's label stays (a script or move that ended, or was stopped: still Script or Move), else idle."""
        s = self.session
        with s.runner.lock:
            m = s.host.mode
            done = isinstance(m, ScriptRun) and m.over(s.host.t)
            if done and isinstance(m, ScriptRun):
                self.completed = max(self.completed, m.scale)
            tr, mt, mark = self.trial, self.meter, self.trial_mark
            self.trial = self.meter = None
            trial_done = tr is not None and tr.over(s.host.t) and why is None
            ht, self.hold_tap = self.hold_tap, None
            trim = None if s.host.trim is None else s.host.trim.copy()
            if ht is not None:
                ht.detach()
            s.host.mode, self.started_by = Hold(s.host.setpoint), None
            rec, self.recording = self.recording, None
            if rec is not None:
                rec.detach()  # (under the tick's lock: no tick is half through the tap)
        if not keep_label:
            s.mode = "idle"
        if tr is not None:
            ended = "done" if trial_done else why or "stopped"
            from . import realmodes
            loop = s.runner.since(mark)
            overrun = loop["overruns"] / max(1, loop["ticks"])
            # Trade-off: finish() runs on the watchdog thread after the Hold is set above, outside the runner lock, so the stop is not delayed; its
            # Ladder.add F_FULLFSYNC (up to ~260 ms measured) only lags this thread's next watch tick, never the stop or the tick.
            ev = realmodes.finish(tr, mt, ended, self.trial_sig, self.spec.kind, realmodes.store_path(self.spec.kind), overrun)
            self._out({"type": "trial", "stage": tr.stage, "mode": tr.mode, "ended": ended, "ok": bool(ev and ev.ok), "run": tr.record})
            done = trial_done
            if ht is not None and trial_done:  # the level hold's file, as ident/step_level.py reads it (calrecord.runs_dir)
                from ..cal import calrecord
                t_release = ht.release_time()  # the proposed release (host/tapes/holdtap.py); the trial's start when none is seen
                ht.save(calrecord.runs_dir() / f"{tr.record}.npz", tr.t0 if t_release is None else t_release, trim)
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
                    running = isinstance(m, (ScriptRun, realmove.Go))
                    tr = self.trial
                    over = (running and m.over(h.t)) or (self.recording is not None and not running and tr is None)  # (or the host dropped it: the machine left `on`)
                    if tr is not None and self.meter is not None:
                        self.meter.sample(h.t, h.measured(), lost=h.lost is not None)
                    trial_over = tr is not None and tr.over(h.t)
                if lost and running and not over:  # a certified move or script ends at rest; held mid-way, its speed drops to 0 in one tick
                    if self._finishing != by:  # (30,394 deg/s² on 11-30, the acceleration guard stopped the machine): it runs on to its end, held there
                        self._finishing = by
                        self.session.log.add("leader_left", why=f"page #{by} no longer leads: the certified {type(m).__name__} runs to its end")
                elif lost:
                    self._finishing = None
                    self.hold(f"page #{by} no longer leads (the lease is {self.lease.holder})")
                elif trial_over:
                    self.hold()
                elif over:  # a script that has run its length: held at home, the recording (if any) written
                    self._finishing = None
                    self.hold(keep_label=True)
            except Exception as e:  # the check failed: the safe side, a Hold, and told; the thread goes on
                self._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
                self.hold(f"the watchdog failed ({type(e).__name__}): holding")
