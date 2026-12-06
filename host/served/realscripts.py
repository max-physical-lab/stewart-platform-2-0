"""The run of a saved routine on the served machine (host/served/reallive.py, `--machine emu|real:<dev>`), and its Stop: the one scripted trajectory the host
plays (a routine: host/routines, host/served/routinerun.py; the generators make them, host/routines/generators).

A routine is a `Script` (host/rules/scriptmath.py): a trajectory as offsets about home, a duration. The machine runs it as `ScriptRun` (host/session/scriptrun.py:
the certified way home first, then the trajectory about home). What a run is held to, at its start (`start`):

- the machine is on and its pose known (Session.require_on); the zeros are checked (host/calrun/zerocheck.py); no script is already running;
- the whole trajectory, sampled at the host's tick, is asked of the motion space (the stream's FAST wall; a pose it refuses is a refusal naming the
  time) and its way home (Session.way_home) is certified too, both in the certify worker's process (host/safety/certify.py: on this process's GIL they
  made the tick 1-5 ms late for seconds);
- it is never slowed: a crank past its speed or acceleration limit refuses it (routinerun.refuse); there is no rung of a ladder for a run (it is
  certified and refused, or it runs as designed; `amp` is the operator's own multiplier);
- it is the lease holder's (host/served/realcmd.py), is always recorded, and ends in a Hold at home the moment it is over (`RealLive.watchdog`), or
  when its page is gone, a Stop comes, or the machine leaves `on`."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from host.cal import zerogate
from host.session.host import Hold
from host.session.policy import CERTIFY_S
from host.session.scriptrun import ScriptRun

from ..safety import admission, certify
from . import routinerun

LIMIT = CERTIFY_S  # s a certification call's worker may say nothing (worker.CallFuture.answer): its walk tells its progress, so only a stuck one is cut, however long the walk (#416)
ROUTINE = routinerun.NAME  # the name a `script` command gives for it


CHECK_SHARE = (0.0, 0.9)  # a script start's percent (the whole certification, `certify.Watch`): its check is most of the run (docs/process/449-run-latency.md)
WAY_SHARE = (0.9, 1.0)  # ... and its way home the rest


class CertifyTimeout(ValueError):
    """A certification call whose worker said nothing for LIMIT s (what `ask` raises for it; its text says so)."""


def ask(walks, name: str, *args, watch: certify.Watch | None = None, share: tuple[float, float] = (0.0, 1.0)):
    """`walks.call(name, *args)` and its answer, while the worker keeps talking (no word for LIMIT s: stuck). Then the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/safety/certify.py Certifier does the same): the next start does not queue behind it.
    `watch`: told the call and its progress (what the frames say while it runs); a Stop that came during it (watch.stopped) is a refusal here,
    whatever the call returned or raised (a call cancelled before it started raises its own words): nothing it certified is installed."""
    gen = None if watch is None else watch.begin(share)
    f = walks.call(name, *args, progress=None if watch is None else (lambda stage, fraction: watch.progress(stage, fraction, gen)))
    if watch is not None:
        watch.attach(f)
    try:
        got = f.answer(LIMIT)
    except TimeoutError as e:
        walks.cancel(f)
        certify.restart_after_grace(walks, f)
        raise CertifyTimeout(f"{name}: not certified: the certify worker said nothing for {LIMIT:g} s (stuck): not run") from e
    except Exception:
        if watch is not None and watch.stopped:
            raise ValueError(f"{name}: not run: a Stop came while it was certified") from None
        raise
    if watch is not None and watch.stopped:
        raise ValueError(f"{name}: not run: a Stop came while it was certified")
    if watch is not None:
        watch.finish(gen)
    return got


def certified(walks, loaded: routinerun.Loaded, home, rate: float, rig: dict, watch: certify.Watch | None = None):
    """The routine's whole trajectory in the motion space and its fastest crank, settled in the certify worker (host/safety/certify.py: its own process,
    so the host's tick keeps its time) or ValueError. -> (what `Session.way_home` plans the way home with (also in the worker, about `rig`: the
    session's twin's rig, the one the planner and the judge use), the check: {peak, cap} deg/s, k the slow-down the caps need (1: none; a run
    with k > 1 is refused, routinerun.refuse)). The routine's table goes to the worker whole (not a path to read)."""
    label = loaded.script().label
    try:
        got = ask(walks, "script_check", loaded.params, np.asarray(home, float).tolist(), rate, loaded.routine.samples, watch=watch, share=CHECK_SHARE)
    except CertifyTimeout:
        raise
    except Exception as e:  # a worker that failed or is not there is a refusal, not a run
        if watch is not None and watch.stopped:
            raise ValueError(f"{label}: not run: a Stop came while it was certified") from None
        raise ValueError(f"{label}: not certified ({type(e).__name__}: {e})") from e
    if (refused := admission.refusal(label, got)) is not None:
        raise refused
    return (lambda start, target, r: ask(walks, "plan_home", start, target, r, rig, watch=watch, share=WAY_SHARE)), got


def start(live, page, loaded: routinerun.Loaded, recording) -> None:
    """A routine's start, refused (ValueError) before anything changes: the machine on, its zeros checked, nothing running, the whole trajectory and
    the way home in the motion space, the crank within its speed and acceleration limits (never slowed: routinerun.refuse). Then it is the host's, under
    `page`'s lease, and `recording` (a routine is always recorded: host/served/realcmd.py record makes it; None only while a session recording is on, whose
    tape holds the run) taps the host.
    `loaded` is read once by the command (routinerun.resolve). Both certifications are said in the frames (`certifying`: kind record and the routine's
    name); a Stop during them refuses it."""
    s = live.session
    if isinstance(s.host.mode, ScriptRun):
        raise ValueError("a script is running: Stop it first")
    s.require_on()
    if (why := zerogate.gate(live)) is not None:  # a routine drives: its zeros are checked first (host/calrun/zerocheck.py)
        raise ValueError(f"script: {why}")
    p = s.ready()[0]
    epoch = live.admitted_epoch()  # (a Stop after this command was admitted voids this run, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # (what the certification starts from: `drive` looks at it again)
    watch = certify.Watch({"kind": "script" if recording is None else "record", "name": loaded.name})
    live.planning = watch  # the frames' `certifying` while the two certifications run (host/served/realframe.py); a Stop cancels them, from here on
    try:
        walks = watch.worker = certify.worker(p.signature)  # (made under the Watch: a Stop while it is made is seen)
        if watch.stopped:
            raise ValueError(f"{loaded.name}: not run: a Stop came while it was certified")
        plan, got = certified(walks, loaded, p.home, s.runner.rate, p.rig, watch)
        way = s.way_home(plan)
        routinerun.refuse(loaded, got, way.T)  # (a routine is never slowed: it is refused past its caps)
        t0 = s.runner.next
        if recording is not None:
            recording.meta["script_t0"] = t0 + way.T  # the routine's own time 0, host s (after the way home): the recording's windows are cut from it
            recording.meta["script_T"] = loaded.script().duration  # its length, s (a playback's frames say how far into it they are)
        live.drive(page, ScriptRun(ROUTINE, way, t0, script=loaded.script()), recording, since, epoch, label="script")
        s.log.add("script", name=ROUTINE, **loaded.params, peak=round(got["peak"], 1), cap=round(got["cap"], 1), accel=round(got["accel"]))
    finally:  # (kept until the drive returns: a Stop in the gap before the install cancels the start, see stop)
        live.planning = None


def stop(live) -> None:
    """stopScript (every page's): what drives the host is held where it is, whichever mode it is (a script, a Go, a Stream, a Balance trial):
    a Hold at the setpoint, the trial ended as stopped. A certification under way (a start's or a Go's, its Watch set until its drive
    returns) is cancelled: its worker call stops at its next sample and what it returns is not installed (`ask` refuses the command), and
    the start is voided by its Stop epoch (`drive`) before the install, and a Stop that lands after the drive's check holds the mode the drive
    installed (its hold runs under the runner's lock, after the install). Nothing driving and nothing
    certifying: refused. A Stop while only a certification runs (nothing driving yet) cancels it and succeeds: there is nothing to hold, and the
    cancel is the stop. The words and this docstring say the same thing (pinned by test_certify_watch)."""
    watch = live.planning
    if watch is not None:
        watch.cancel()
    # The mode is read under the runner's lock, which drive holds from its epoch check through its install (round 11 #135): a Stop that lands
    # in that window waits for the install, so it sees the installed mode and holds it. A Hold read here means the drive has not installed yet,
    # and its check (the Stop's epoch bump came first) refuses it.
    with live.session.runner.lock:
        driving = _driving(live)
    if driving:
        live.hold(keep_label=True, stopped=True)
    elif watch is None:
        raise ValueError("Stop: no script is running")


def _driving(live) -> bool:
    """A mode that moves the host: anything but a Hold (or nothing)."""
    m = live.session.host.mode
    return m is not None and not isinstance(m, Hold)
