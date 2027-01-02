"""The watchdog's pass over the served machine (host/served/reallive.py RealLive.watchdog): what runs is left to run, or ends (a page gone, a guard
trip, a lost camera, the daemon's drop, its own end), and the hold it asks for is host/served/realhold.py's."""

from __future__ import annotations

from host.base import heap
from host.calrun import calcurrent
from host.rules import zeros
from hwc.serve.machine.modes import Hold
from host.session.modes import LOST, Balance
from host.session.scriptrun import ScriptRun

from . import realmove, realpark, realsessionrec
from .realhold import ended_unjudged


def mode_state(live, h) -> tuple:
    """The watchdog's reading under the runner's lock: (who started it, the lease lost, the mode, a run, the run over, the trial over)."""
    by = live.started_by
    lost = live.leader_gone() and not isinstance(h.mode, Hold)
    m = h.mode
    running = isinstance(m, (ScriptRun, realmove.Go))
    tr = live.trials.trial
    over = (running and m.over(h.t)) or (
        live.recs.recording is not None and not running and tr is None
    )  # (or the host dropped it: the machine left `on`)
    cut = h.power != "on" and not isinstance(
        m, Hold
    )  # (a motion on a machine no longer driven: a script's progress stands still, it never ends)
    if tr is not None and live.trials.meter is not None and not tr.over(h.t):
        live.trials.meter.sample(h.t, h.measured(), lost=h.lost is not None, asked=h.setpoint)
    return by, lost, m, running, over, tr is not None and tr.over(h.t), cut


def camera_lost(s, m: Balance) -> str | None:
    """Why a balance has to end for its camera: it broke, or sent no picture for LOST. None: it has not, or the estimate is still good to go on (LOST from
    the last sighting). Pictures without a ball are no reason: the law rests the plate by itself and takes the ball up again when it is put back."""
    if (camera := s.runner.sensor) is None:
        return None
    now, fault = s.runner.clock.now(), camera.fault
    if fault is not None:
        return None if m.est.x is not None and now - m.est.seen < LOST else f"the camera stopped: {fault}"
    gap = camera.age(now)
    return None if gap < LOST else f"the camera sent no picture for {gap:.1f} s: levelling the plate"


def _put_down(s, meter, m: Balance, why: str | None, left: bool) -> None:
    if not m.ending:
        m.left = left
        s.log.add("put_down")
        if meter is not None:
            meter.close(s.host.t)
    if why:
        m.level_off(why)
    else:
        m.end()


def _level_first(s, meter, lost: bool, trial_over: bool) -> tuple[bool, bool, str | None]:
    """Lease loss, timeout and interrupted feedback as the watchdog should act on them under the runner lock.
    A balance first puts the ball down. With no feedback it goes straight to level. A lost pose cannot wait for a pose order."""
    h, m = s.host, s.host.mode
    if not isinstance(m, Balance):
        return lost, trial_over, None
    why = m.level_reason or camera_lost(s, m)
    if h.lost is not None or m.levelled:
        if h.lost is not None and why:
            why = f"{why}; {h.lost}"
        return m.left if m.ending else lost, trial_over, why
    if why or trial_over or lost:
        _put_down(s, meter, m, why, left=lost and not trial_over)
    return False, False, None


def _new_trip(run) -> str | None:
    """A guard trip the watchdog has not held on yet (under the runner's lock): its why, once per trip; None: none new."""
    n = run.trips
    if n == run.trips_held:
        return None
    run.trips_held = n
    return run.tripped or "a runtime guard stopped the drives"


def daemon_dropped(machine, runner, mode) -> str | None:
    """The run `mode` ended by the daemon (#1525): its why, once; None: none. A Go is marked dropped, so its verdict says `dropped` with the
    daemon's reason (realmove.ended) instead of running out its time and reading `short`. Only the abandon of `mode`'s own trajectory ends it:
    the id it names is the one `mode`'s path was given (hwc/serve/machine/orders.py path_of), so an abandon read late never ends a later run, and a
    stream's (no id) is only the machine's log row. Each abandon is taken once, read or not. Under the runner's lock."""
    if (got := machine.take_abandon()) is None:
        return None
    if got.traj_id is None or runner.orders.path_of(mode) != got.traj_id:
        return None
    if isinstance(mode, realmove.Go):
        mode.dropped = got.why
        if mode.recovery_epoch is not None:
            zeros.end_turns_proven(machine)
    return f"the daemon dropped the motion: {got.why}"


def broken(s, trip: str | None, cut: bool, by=None, since: int | None = None) -> str | None:
    """Why a motion is over before its end: a guard trip (hwc/serve/machine/runner.py on_telemetry: drives stopped, the host in Hold, #417 review r1),
    the G474's host-silence hold while a run is on (`by`: who started it; SC3 #1199), or the machine no longer `on` (a fault, the supply, a
    reboot: #870). None: none. The hold abandons a run installed before it began. One asked for during the hold has ended it (`since`: that hold,
    RealLive.started_hold; hwc/serve/machine/orders.py ready), whatever the last HEALTH still says."""
    if trip is not None:
        return f"guard trip: {trip}"
    if by is not None and (held := s.machine.motion_hold()) is not None and held != since:
        return f"the G474 holds after a host silence (hold {held}): the motion is abandoned, and a new motion ends the hold"
    if not cut:
        return None
    st = s.machine.status()
    return f"because the machine left `on`: {st.fault or st.state}"


def _cut_short(s, mode) -> str | None:
    """Why `mode` ends early, under the runner's lock. The daemon's verdict is told once."""
    dropped = daemon_dropped(s.machine, s.runner, mode)
    slow = mode.too_slow if isinstance(mode, ScriptRun) else None
    return dropped or slow


def go_over(live, s, go: realmove.Go, by, lost: bool) -> None:
    """The watchdog's pass on a Go that has run its length. A park's is released at the park pose (realpark.settle; before `lost`: a page that asked
    to park and left still gets it parked). A move is held where the plate has arrived (realmove.settle, #1536), the page that left told so. No trial
    runs under either: a Go's install ends it (`make_way`)."""
    live._finishing = None
    if go.park:
        realpark.settle(live, s, go)
        return
    why = f"page #{by} no longer leads (the lease is {live.lease.holder})" if lost else None
    realmove.settle(live, s, go, why)


def _recovery_hold_locked(live, s, sp, mode):
    if not isinstance(mode, realmove.Go) or mode.recovery_epoch is None:
        return None, None
    try:
        why = mode.recovery_check() if mode.recovery_check is not None else "recovery guard missing"
    except Exception as e:  # noqa: BLE001 a failed guard never authorizes motion
        why = f"recovery guard failed: {type(e).__name__}: {e}"
    if why is None:
        return None, None
    zeros.end_turns_proven(s.machine)
    mode.dropped = why
    return live.hold_locked(why, False, session=s, spec=sp), why


def _run_to_end(live, s, m, by, lost, running, over, trial_over) -> None:
    """The watchdog's pass on what runs in `m` with nothing cutting it short: it is left to run, or ends where its end has come."""
    if (
        lost and running and not over
    ):  # a certified move or script ends at rest; held mid-way, its speed drops to 0 in one tick
        if (
            live._finishing != by
        ):  # (30,394 deg/s² on 11-30, the acceleration guard stopped the machine): it runs on to its end, held there
            live._finishing = by
            s.log.add(
                "leader_left", why=f"page #{by} no longer leads: the certified {type(m).__name__} runs to its end"
            )
    elif over and isinstance(
        m, realmove.Go
    ):  # a finished move: a park's released, a move's held where the plate has arrived (#1536)
        go_over(live, s, m, by, lost)
    elif lost:
        live._finishing = None
        live.hold(f"page #{by} no longer leads (the lease is {live.lease.holder})", ends=m)
    elif trial_over:
        live.hold(ends=m)
    elif over:  # a script that has run its length: held at home, the recording (if any) written
        live._finishing = None
        live.hold(label=None, ends=m)


def watch(live) -> None:
    """One pass of the watchdog, on the session as it is now: a demote or a relink's adoption swaps it (a sim reset, a replug); a host
    read once at the thread's start was the old session's after that (a finished move never held, a lost lease never seen: #351)."""
    s, sp = live.snapshot()
    try:
        with s.runner.lock:
            by, lost, m, running, over, trial_over, cut = mode_state(live, s.host)
            recovery_end, recovery_why = _recovery_hold_locked(live, s, sp, m)
            trip = _new_trip(s.runner)
            short = _cut_short(s, m)
            lost, trial_over, levelled = _level_first(s, live.trials.meter, lost, trial_over)
            short = short or levelled
        if recovery_end is not None:
            live.hold_after(recovery_end, recovery_why, session=s)
            return
        broke = broken(s, trip, cut, by, live.started_hold)
        if (
            broke or short
        ) is not None:  # the run, trial and lease end here as any hold ends them, the recording saved and told why
            live._finishing = None
            live.hold(broke or short, ends=None if broke else m)  # (a broken machine holds whatever drives it by now)
        else:
            _run_to_end(live, s, m, by, lost, running, over, trial_over)
        realsessionrec.watch(live)
        calcurrent.expire(live, isinstance(m, Hold))
        live.idle.watch()
        heap.powered(realsessionrec.powered(live))
    except Exception as e:  # noqa: BLE001 the check failed: the safe side, a Hold, and told; the thread goes on
        live._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
        live.hold(f"the watchdog failed ({type(e).__name__}): holding")
    _journal_unjudged(live, s)


def _journal_unjudged(live, s) -> None:
    """`ended_unjudged` in the watchdog's pass on session `s`: a failure is logged, never raised."""
    try:
        ended_unjudged(live)
    except Exception as e:  # noqa: BLE001 the journal's rows are evidence, never a reason to hold
        s.log.add("job_end_unrecorded", error=repr(e))
