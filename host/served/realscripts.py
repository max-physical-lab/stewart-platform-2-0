"""The run of a saved routine on the served machine (host/served/reallive.py, `--machine emu|real:<dev>`), and its Stop: the one scripted trajectory the host
plays (a routine: host/routines, host/served/routinerun.py; the generators make them, hwc.serve.routines.generators).

A saved routine is a compiled executable (host/routines/compiled.py): its table, the conditions it was compiled under and the verdict of the walk that
judged it. The machine runs it as `ScriptRun` (host/session/scriptrun.py): the certified way home first when the plate is elsewhere, then the table as it
is. What a run is held to, at its start (`start`), in this order, so nothing moves for a routine that cannot run:

- the machine is on and its pose known (Session.require_on); the zeros are checked (host/calrun/zerocheck.py); no script is already running;
- its verdict is this machine's (`judged`): the stored one when the routine was compiled under these conditions, else the table is walked again here, in the
  certify worker, once per hub (the saved file is never changed);
- that verdict is a pass and the routine is never slowed: a pose outside the motion space, or a crank past its speed or acceleration limit, refuses it
  (routinerun.refuse);
- the way home is certified (`way_home`). A Stop from the press on ends the whole run, the judging and the planning included;
- it is the lease holder's (host/served/realcmd.py), is always recorded, and ends in a Hold where it ends the moment it is over (`RealLive.watchdog`), or
  when its page is gone, a Stop comes, or the machine leaves `on`."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from hwc.serve.control.work import STOP_CAME
from hwc.serve.machine.modes import Hold, cut
from hwc.serve.refused import refused_for
from hwc.serve.routines import model

from host.cal import zerogate
from host.routines import compiled
from host.session.policy import CERTIFY_S
from host.session.scriptrun import AtHome, ScriptRun

from ..safety import certify
from . import routinerun

LIMIT = CERTIFY_S  # s a certification call's worker may say nothing (worker.CallFuture.answer): its walk tells its progress, so only a stuck one is cut, however long the walk (#416)
ROUTINE = routinerun.NAME  # the name a `script` command gives for it
VERDICTS: dict[
    str, compiled.Stamp
] = {}  # what this process judged at a Run, by the table and the conditions (hwc.serve.routines.model.id_of)
AT_HOME = 1e-6  # mm and deg: a setpoint this near home is home (floating point): nothing to plan


class CertifyTimeout(ValueError):
    """A certification call whose worker said nothing for LIMIT s (what `ask` raises for it; its text says so)."""


def ask(walks, name: str, *args, watch: certify.Watch | None = None, share: tuple[float, float] = (0.0, 1.0)):
    """`walks.call(name, *args)` and its answer, while the worker keeps talking (no word for LIMIT s: stuck). Then the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/safety/certify.py Certifier does the same): the next start does not queue behind it.
    `watch`: told the call and its progress (what the frames say while it runs); its work over meanwhile (a Stop, say) is a refusal here,
    whatever the call returned or raised (a call cancelled before it started raises its own words): nothing it certified is installed."""
    gen = None if watch is None else watch.begin(share)
    f = walks.call(
        name, *args, progress=None if watch is None else (lambda stage, fraction: watch.progress(stage, fraction, gen))
    )
    if watch is not None:
        watch.attach(f)
    try:
        got = f.answer(LIMIT)
    except TimeoutError as e:
        walks.cancel(f)
        certify.restart_after_grace(walks, f)
        raise CertifyTimeout(
            f"{name}: not certified: the certify worker said nothing for {LIMIT:g} s (stuck): not run"
        ) from e
    except Exception:
        if watch is not None:
            watch.work.check(f"{name}: ")
        raise
    if watch is not None:
        watch.work.check(f"{name}: ")
        watch.finish(gen)
    return got


def judged(s, p, loaded: routinerun.Loaded, watch) -> routinerun.Loaded:
    """`loaded` with this machine's verdict: its own stamp when that was made under these conditions, else the one walked here (kept for the next Run)."""
    now = compiled.conditions(p.signature, s.runner.rate, p.home)
    if compiled.stands(loaded.stamp, now):
        return loaded
    key = model.id_of(loaded.routine.id, {"conditions": now})
    if key not in VERDICTS:
        walks = watch.worker = certify.planner(p.signature)
        home, r = np.asarray(p.home, float).tolist(), loaded.routine
        got = ask(walks, "script_check", loaded.params, home, s.runner.rate, r.samples, watch=watch, share=(0.0, 0.8))
        VERDICTS[key] = compiled.stamp_of(now, got)
    return replace(loaded, stamp=VERDICTS[key])


def ask_way_home(walks, start, home, rate, rig, watch, share: tuple[float, float] = (0.0, 1.0)):
    """The fixed way home asked of the certify worker (host/served/certjobs.py plan_home, no speed:
    host/session/homeplan.py). Balance's start (host/served/realmodes.py) and a routine's ask alike."""
    return ask(walks, "plan_home", start, home, rate, rig, watch=watch, share=share)


def way_home(s, p, since: np.ndarray, watch):
    """The plate's way from where it stands to home before the routine: nothing (T 0) when it stands at home, else the one certified fixed way
    home (Session.way_home, planned in the certify worker), from `since`."""
    home = np.asarray(p.home, float)
    if np.allclose(since, home, rtol=0.0, atol=AT_HOME):
        return AtHome(home)
    walks = watch.worker = certify.planner(p.signature)
    return s.way_home(
        lambda start, _home, r: ask_way_home(walks, start, home, r, p.rig, watch, share=(0.8, 1.0)), start=since
    )


def refuse_running(live) -> None:
    """ValueError while a routine runs: no other start takes its place, a Stop comes first."""
    if isinstance(live.session.host.mode, ScriptRun):
        raise ValueError("a script is running: Stop it first")


def start(live, page, loaded: routinerun.Loaded, recording) -> None:
    """A routine's start, refused (ValueError) before anything changes: the machine on, its zeros checked, nothing running, the routine's
    verdict on this machine a pass (never slowed: routinerun.refuse), the way home certified when the plate is not there. Then it is
    the host's from the next tick, under `page`'s lease, and `recording` (a routine is always recorded: host/served/realcmd.py record makes it; None only
    while a session recording is on, whose tape holds the run) taps the host. From home, with a verdict that stands, nothing here waits for a worker;
    else the frames say `certifying` meanwhile and a Stop cancels it.
    `loaded` is read once by the command (routinerun.resolve)."""
    refuse_running(live)
    s = live.session
    script = loaded.script()
    work = live.work  # (over once a Stop comes after this command, even after an Enable: `drive`)
    watch = certify.Watch(work, {"kind": "script", "name": script.label, "mode": "script"})
    with certify.certifying(live, watch):
        s.require_on(settle=True, still=watch)
        if (
            why := zerogate.drive_gate(live)
        ) is not None:  # a routine drives: its zeros are checked first (host/calrun/zerocheck.py)
            raise refused_for("script", why)
        p = s.ready()[0]
        with s.runner.lock:
            since = s.host.setpoint.copy()  # (`drive` looks at it again: a setpoint that moved since voids the start)
        loaded = judged(s, p, loaded, watch)
        routinerun.refuse(loaded)
        way = way_home(s, p, since, watch)
        run = ScriptRun(ROUTINE, way, s.runner.next, script=script)  # (its start is the install's: `drive` rebases it)
        live.drive(page, run, recording, since, work)
    assert loaded.stamp is not None  # (`judged` gave it one)
    check = loaded.stamp["check"]
    s.log.add(
        "script",
        name=ROUTINE,
        **loaded.params,
        peak=round(check["peak"], 1),
        cap=round(check["cap"], 1),
        accel=round(check["accel"]),
        way_s=round(way.T, 2),
    )


def stop(live) -> None:
    """stopScript (every page's): what drives the host is held where it is, whichever mode it is (a script, a Go, a Stream, a Balance trial):
    a Hold at the setpoint, the trial ended as stopped. A start under way (its Watch set from its first wait until its drive
    returns) is cancelled: its worker call stops at its next sample and what it returns is not installed (`ask` refuses the command), and
    the start is voided by its Stop count (`drive`) before the install, and a Stop that lands after the drive's check holds the mode the drive
    installed (its hold runs under the runner's lock, after the install). Nothing driving and nothing
    certifying: refused. A Stop while only a certification runs (nothing driving yet) cancels it and succeeds: there is nothing to hold, and the
    cancel is the stop. The words and this docstring say the same thing (pinned by test_certify_watch)."""
    watch = live.planning
    if watch is not None:
        watch.work.end(STOP_CAME)
    # The mode is read under the runner's lock, which drive holds from its epoch check through its install (round 11 #135): a Stop that lands
    # in that window waits for the install, so it sees the installed mode and holds it. A Hold read here means the drive has not installed yet,
    # and its check (the Stop's epoch bump came first) refuses it.
    with live.session.runner.lock:
        if driving := _driving(live):
            cut(live.session.host, "stopScript")
    if driving:
        live.hold(label=None, stopped=True)
    elif watch is None:
        raise ValueError("Stop: no script is running")


def _driving(live) -> bool:
    """A mode that moves the host: anything but a Hold (or nothing)."""
    m = live.session.host.mode
    return m is not None and not isinstance(m, Hold)
