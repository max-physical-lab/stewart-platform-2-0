"""The served machine's hold (host/served/reallive.py RealLive.hold): the host holds where it is, in two parts. `locked` is the part under the
runner's lock (the mode's hand-over, the trial's and recording's detach, the Stop's trim freeze); `after` is the part after it (the label, the
trial's finish on its own thread, the recording's save, the watchdog's word). Functions over the served machine (`live`), so RealLive stays
under the 500-line rule."""

from __future__ import annotations

from host.session.brake import stop_mode
from host.session.scriptrun import ScriptRun
from . import realmodes, realrecord


def locked(live, why: str | None, stopped: bool):
    """hold's part under the runner's lock (the mode, the trial's and recording's hand-over). Returns what `after` needs."""
    s = live.session
    if stopped:  # a Stop's trailing hold freezes the trim (round 9 decision 4): the only hold that creates a freeze. Every other hold leaves it
        s.host.trim_frozen = True  # as it is (frozen stays frozen; an unfrozen trim keeps repairing a held machine); a NEW drive's install thaws it
    m = s.host.mode
    done = isinstance(m, ScriptRun) and m.over(s.host.t)
    if done and isinstance(m, ScriptRun):
        live.completed = max(live.completed, m.scale)
    tr, mt, mark = live.trial, live.meter, live.trial_mark
    sig, kind = live.trial_sig, (live.spec.kind if tr is not None else "")  # (read here: a quick new trial may replace them later)
    live.trial = live.meter = None
    trial_done = tr is not None and tr.over(s.host.t) and why is None
    ht, live.hold_tap = live.hold_tap, None
    trim = None if s.host.trim is None else s.host.trim.copy()
    if ht is not None:
        ht.detach()
    s.host.mode, live.started_by = stop_mode(s.host), None  # (braked to rest from the command's velocity: #347)
    rec, live.recording = live.recording, None
    if rec is not None:
        rec.detach()  # (under the tick's lock: no tick is half through the tap)
    return done, tr, mt, mark, sig, kind, ht, trim, trial_done, rec


def after(live, end, why: str | None, keep_label: bool) -> None:
    """hold's part after the runner's lock: the label, the trial's finish (its own thread), the recording's save, the watchdog's word."""
    s = live.session
    done, tr, mt, mark, sig, kind, ht, trim, trial_done, rec = end
    if not keep_label:
        s.mode = "idle"
    done = trial_done if tr is not None else done  # a trial's verdict; a script's own end (hold's check) when no trial is under way
    if tr is not None:
        ended = "done" if trial_done else why or "stopped"
        loop = s.runner.since(mark)
        overrun = loop["overruns"] / max(1, loop["ticks"])
        # The finish (judge, the Ladder's F_FULLFSYNC: up to ~260 ms measured, the level hold's file) runs on its own thread, so a Stop that
        # called hold (on the StopQueue thread) is not delayed by it. Its evidence message follows when it is written.
        realmodes.start_finisher(live, live.end.guarded(lambda: realmodes.finish_trial(live, tr, mt, ended, sig, kind, overrun, ht, trim, trial_done), "trial-finish"))
    if rec is not None:
        realrecord.save_soon(live, rec, "done" if done else why or "stopped")
    if why is not None:
        s.log.add("watchdog_hold", why=why)
        live._out({"type": "error", "message": f"holding: {why}"})
