"""The run of a saved routine on the served machine (host/served/reallive.py, `--machine emu|real:<dev>`), and its Stop: the one scripted trajectory the host
plays (a routine: host/routines, host/served/routinerun.py; the generators make them, host/routines/generators).

A saved routine is a compiled executable (host/routines/compiled.py): its table, the conditions it was compiled under and the verdict of the walk that
judged it. The machine runs it as `ScriptRun` (host/session/scriptrun.py) from the first tick, as it is: a Run walks nothing and plans nothing. What a run
is held to, at its start (`start`):

- the machine is on and its pose known (Session.require_on); the zeros are checked (host/calrun/zerocheck.py); no script is already running;
- the plate is at home (`at_home`): a routine starts from home, and bringing it there is a Move, certified on its own, not part of a run (`host.client run`
  sends that Move first: host/client/trials.py);
- the routine was compiled for this machine (`compiled.refusal`: the space signature, rig, tick rate, home and judge it was stamped with are this machine's),
  else "compiled for another machine: recompile" (never a walk, never a rewrite: the compile is the only walker, host/served/realroutines.py);
- its stored verdict passed and is never slowed: a pose outside the motion space, or a crank past its speed or acceleration limit, refuses it
  (routinerun.refuse); there is no rung of a ladder for a run;
- it is the lease holder's (host/served/realcmd.py), is always recorded, and ends in a Hold where it ends the moment it is over (`RealLive.watchdog`), or
  when its page is gone, a Stop comes, or the machine leaves `on`."""

from __future__ import annotations


import numpy as np

from host.base.rigdata import HOME_TOL, WAY_SPEED
from host.cal import zerogate
from host.routines import compiled
from host.session.host import Hold
from host.session.policy import CERTIFY_S
from host.session.scriptrun import AtHome, ScriptRun

from ..safety import certify
from . import routinerun

LIMIT = CERTIFY_S  # s a certification call's worker may say nothing (worker.CallFuture.answer): its walk tells its progress, so only a stuck one is cut, however long the walk (#416)
ROUTINE = routinerun.NAME  # the name a `script` command gives for it


class CertifyTimeout(ValueError):
    """A certification call whose worker said nothing for LIMIT s (what `ask` raises for it; its text says so)."""


def ask(walks, name: str, *args, watch: certify.Watch | None = None, share: tuple[float, float] = (0.0, 1.0)):
    """`walks.call(name, *args)` and its answer, while the worker keeps talking (no word for LIMIT s: stuck). Then the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/safety/certify.py Certifier does the same): the next start does not queue behind it.
    `watch`: told the call and its progress (what the frames say while it runs); a Stop that came during it (watch.stopped) is a refusal here,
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
        if watch is not None and watch.stopped:
            raise ValueError(f"{name}: not run: {watch.why}") from None
        raise
    if watch is not None and watch.stopped:
        raise ValueError(f"{name}: not run: {watch.why}")
    if watch is not None:
        watch.finish(gen)
    return got


def home_offset(session) -> float | None:
    """How far the plate's setpoint is from home: the farthest crank, deg, through the host's IK (None: one of the two poses is out of the IK's reach)."""
    p = session.ready()[0]
    with session.runner.lock:
        setpoint = session.host.setpoint.copy()
    q, ok = session.host.ik.reach(setpoint)
    q0, ok0 = session.host.ik.reach(np.asarray(p.home, float))
    if not (np.all(ok) and np.all(ok0)):
        return None
    return float(np.degrees(np.abs(np.asarray(q) - np.asarray(q0)).max()))


HOME_WAY = "Move home first: `move --target home`"  # (the page's button and the command line's verb; host/client/trials.py matches the first words)


def at_home(session) -> str | None:
    """Why the plate is not at home (None: it is): a routine starts from home. The setpoint's cranks against home's, within HOME_TOL (host/base/rigdata.py: the
    rig's own at-home tolerance, deg of a crank), through the host's IK."""
    off = home_offset(session)
    if off is None:
        return f"not at home: {HOME_WAY}"
    return (
        None
        if off <= HOME_TOL
        else f"not at home: {HOME_WAY} (a crank is {off:.2f}° from its home, the most is {HOME_TOL:g}°)"
    )


def _ease_in(s, p, since: np.ndarray):
    """The plate's way from where it stands to home before the routine: nothing (T 0) when it stands at home, else a minimum-jerk move within the cranks' acceleration
    cap (host/rules/plan.py, held by host/safety/admission.py as every plan is). `at_home` admits a setpoint up to HOME_TOL from home (a Hold seeded from the read after
    an Enable stands where the plate reads, not where it was sent): a routine that began at home's own pose from there would step the command, and the runtime's
    acceleration guard (host/safety/accel.py) stops a step of 0.04 deg in one tick (#575). The way is inside the tolerance of home, which is inside the motion space."""
    from host.rules.dynamics import model_for  # lazy: the dynamics model
    from host.rules.plan import plan_path  # lazy: the planner
    from host.safety import admission  # lazy: the judge

    home = np.asarray(p.home, float)
    if np.array_equal(since, home):
        return AtHome(home)
    plan = plan_path(model_for(p.rig), s.runner.rate, [since, home], WAY_SPEED)
    admission.move(p.rig, plan, s.runner.rate, "the routine's ease-in to home")
    return plan


def start(live, page, loaded: routinerun.Loaded, recording) -> None:
    """A routine's start, refused (ValueError) before anything changes: the machine on, its zeros checked, nothing running, the routine
    compiled for this machine and its stored verdict a pass, the plate at home (never slowed: routinerun.refuse). Then it is the host's from the next tick, under `page`'s lease,
    and `recording` (a routine is always recorded: host/served/realcmd.py record makes it; None only while a session recording is on, whose tape holds the
    run) taps the host. Nothing here waits for a worker: the start is the host's own few milliseconds.
    `loaded` is read once by the command (routinerun.resolve)."""
    s = live.session
    if isinstance(s.host.mode, ScriptRun):
        raise ValueError("a script is running: Stop it first")
    s.require_on(settle=True)
    if (
        why := zerogate.drive_gate(live)
    ) is not None:  # a routine drives: its zeros are checked first (host/calrun/zerocheck.py)
        raise ValueError(f"script: {why}")
    p = s.ready()[0]
    if (why := compiled.refusal(loaded.stamp, compiled.conditions(p.signature, s.runner.rate, p.home))) is not None:
        raise ValueError(f"{loaded.script().label}: {why}")
    routinerun.refuse(loaded)
    if (
        (why := at_home(s)) is not None
    ):  # (last: the one refusal `host.client run` answers by moving, so nothing moves for a routine that cannot run)
        raise ValueError(f"script: {why}")
    epoch = (
        live.admitted_epoch()
    )  # (a Stop after this command was admitted voids this run, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # (`drive` looks at it again: a setpoint that moved since voids the start)
    ease = _ease_in(s, p, since)
    t0 = s.runner.next
    if recording is not None:
        recording.meta["script_t0"] = (
            t0 + ease.T
        )  # the routine's own time 0, host s: the recording's windows are cut from it (after the ease-in)
        recording.meta["script_T"] = (
            loaded.script().duration
        )  # its length, s (a playback's frames say how far into it they are)
    live.drive(page, ScriptRun(ROUTINE, ease, t0, script=loaded.script()), recording, since, epoch)
    assert loaded.stamp is not None  # (compiled.refusal refused a routine without one)
    check = loaded.stamp["check"]
    s.log.add(
        "script",
        name=ROUTINE,
        **loaded.params,
        peak=round(check["peak"], 1),
        cap=round(check["cap"], 1),
        accel=round(check["accel"]),
    )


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
        live.hold(label=None, stopped=True)
    elif watch is None:
        raise ValueError("Stop: no script is running")


def _driving(live) -> bool:
    """A mode that moves the host: anything but a Hold (or nothing)."""
    m = live.session.host.mode
    return m is not None and not isinstance(m, Hold)
