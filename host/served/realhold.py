"""The served machine's hold (host/served/reallive.py RealLive.hold): the host holds where it is, in two parts. `locked` is the part under the
runner's lock (the mode, the label, the trial's and recording's hand-over); `after` is the part after it (the
trial's finish on its own thread, the recording's save, the watchdog's word); `watch` is the watchdog's pass that decides which hold. A run
(a trial, its camera, its recording) ends here and nowhere else: `make_way` when a mode takes its place, `close` when its session goes. Functions
over the served machine (`live`), so RealLive stays under the 500-line rule."""

from __future__ import annotations

from functools import partial
import logging
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from host import jsonlog
from host.base.linkvocab import LinkError
from host.calrun import calcurrent
from host.rules import zeros
from host.session.basicmodes import Ends
from host.session.brake import stop_mode
from host.session.host import Hold
from host.session.modes import Balance
from host.session.scriptrun import ScriptRun

from . import realmodes, realmove, realpark, realsessionrec, runfiles

if TYPE_CHECKING:
    from host.rtclient.machine import Abandon

_LOG = logging.getLogger("host.served.reallive")
CLOSED = "closed"  # how a recording or a trial ended whose machine's session went (host/served/realsessionrec.py)


def locked(live, why: str | None, stopped: bool, session=None, label: str | None = "idle", spec=None):
    """hold's part under the runner's lock (the mode, the label, the trial's and recording's hand-over). Returns what `after` needs."""
    s0, sp0 = live.snapshot()
    s = s0 if session is None else session
    sp = sp0 if spec is None else spec
    m = s.host.mode
    played = m.outcome() if isinstance(m, ScriptRun) and m.over(s.host.t) else None  # (a script that ran its length)
    tr, mt, mark = live.trials.trial, live.trials.meter, live.trials.mark
    sig, kind = (
        live.trials.sig,
        (sp.kind if tr is not None else ""),
    )  # (read here: a quick new trial may replace them later)
    live.trials.trial = live.trials.meter = None
    cam, live.trials.camera = live.trials.camera, None
    if cam is not None:
        cam.release()  # (the camera's subscription closes with the trial: camd takes its camera back to the board rate, #550; it never waits)
    if mt is not None:
        mt.close(s.host.t)
    trial_done = tr is not None and tr.over(s.host.t) and why is None and not (mt is not None and mt.cut)
    _keep_why(m, why)
    s.host.mode, live.started_by = (
        stop_mode(s.host, label),
        None,
    )  # (braked to rest from the command's velocity: #347; the label with it, under the one lock, #199)
    rec, live.recs.recording = live.recs.recording, None
    if rec is not None:
        rec.detach()  # (under the tick's lock: no tick is half through the tap)
    # After the Hold is in: stopping never waits on the verdict. Still under the lock, so no frame shows the Hold without it.
    moved = _moved(s, m, stopped)
    if moved is not None:
        live.idle.moved = moved
    _job_ended(live, s, m, moved, stopped)
    return played, tr, mt, mark, sig, kind, trial_done, rec, m if isinstance(m, Balance) else None, moved


def _keep_why(mode, why: str | None) -> None:
    """The hold's `why` kept on the motion it ends, unless the command that ends it has said its own (host/session/basicmodes.py cut)."""
    if why is not None and isinstance(mode, Ends) and mode.cut is None:
        mode.cut = why


def _moved(s, m, stopped: bool) -> dict | None:
    """How the move `m` ended (realmove.ended), None for a mode that is no move or a park. A verdict that cannot be read is `stale` (where the plate is
    is not known) and is logged: `after` still runs, the trial's finish and the recording's save too, and the idle park stays pinned (#1117)."""
    if not isinstance(m, realmove.Go) or m.park:
        return None
    return _verdict(s, m, stopped)


def _verdict(s, go: realmove.Go, stopped: bool) -> dict:
    """realmove.ended's verdict on `go`, with `stopped` (a Stop ended it), `job` (host/served/jobs.py) and `why` when it has them: what ended it, the
    verdict's own reason, else `Go.cut`; none when its time was up."""
    try:
        verdict = realmove.ended(s, go)
    except Exception as e:  # noqa: BLE001 whatever the read raises: the hold is already in, so `after` (the trial's finish, the recording, the pin) must still run
        s.log.add("move_end_unread", error=repr(e))
        verdict = {"outcome": "stale", "t": round(s.runner.clock.now(), 6)}
    why = verdict.get("why") or go.cut
    return {
        **verdict,
        **({"why": why} if why else {}),
        **({"stopped": True} if stopped else {}),
        **({"job": go.job} if go.job is not None else {}),
    }


def _job_ended(live, s, m, moved: dict | None, stopped: bool, judged: str | None = None) -> None:
    """How the Go `m`'s job ended and why (its verdict: `moved`, or a park's read here), handed to the job journal (host/served/jobs.py: no disk
    access, so under the runner's lock). Nothing for a mode with no job; a failure is logged, never raised: the hold is in, and the rest of it must run."""
    if not isinstance(m, realmove.Go) or m.job is None:
        return
    try:
        verdict = _verdict(s, m, stopped) if moved is None else moved
        pose = None
        if verdict["outcome"] in ("done", "short"):  # (`stale`: the pose is not known, and reading it may raise)
            pose = [round(float(x), 4) for x in (s.host.measured() if m.parked is None else m.parked)]
        live.jobs.ended(m, verdict, stopped=stopped, pose=pose, judged=judged)
    except Exception as e:  # noqa: BLE001 the journal's row is evidence, not the hold: its loss is logged, the hold goes on
        s.log.add("job_end_unrecorded", job=m.job, error=repr(e))


def ended_unjudged(live) -> None:
    """The watchdog's pass over the jobs whose Go left the host with no hold's verdict (a park's release, a power release, the runner's abandon,
    a session swapped out): each one's end is read now, `judged: watchdog`. On the live session's machine, under its runner's lock; `stale` for
    a Go of a session that is no longer the live one, which nothing runs and whose own host may name it for good."""
    for o in live.jobs.placed_open():
        # after the list: read before it, a Go placed meanwhile on a new session would read as replaced
        s = live.snapshot()[0]
        if o.session is not s:
            why = "the session it ran on was replaced (a demote or a relink): where the plate stopped is not known"
            live.jobs.ended(o.go, {"outcome": "stale", "why": why}, stopped=False, judged="watchdog")
            continue
        with s.runner.lock:
            if s.host.mode is not o.go:
                _job_ended(live, s, o.go, None, False, judged="watchdog")


def _journal_unjudged(live, s) -> None:
    """`ended_unjudged` in the watchdog's pass on session `s`: a failure is logged, never raised."""
    try:
        ended_unjudged(live)
    except Exception as e:  # noqa: BLE001 the journal's rows are evidence, never a reason to hold
        s.log.add("job_end_unrecorded", error=repr(e))


def make_way(live, s, why: str, given: list) -> None:
    """Something is about to be installed on `s` (RealLive.drive, realmodes._start: under the runner's lock, its checks passed): the run under way, if
    any, ends for `why` as at a hold, its taps off before the next recording's go on. Its verdict and its tape are made once the lock is let go
    (`given`: realsessionrec.handover)."""
    if _runs(live):
        given.append(partial(_finish, live, s, locked(live, why, False, session=s), why))


def close(live) -> None:
    """The live session goes (a demote, the shutdown): the session recording and the run under way end as `closed`, written with what they hold. Best
    effort: a failure is logged, never raised, because the stop to the drives and the port's release follow."""
    s = live.session
    for part in (lambda: realsessionrec.finish(live, CLOSED), lambda: _close_run(live, s)):
        try:
            part()
        except Exception as e:  # noqa: BLE001 (said, not raised: the docstring)
            why = f"the session goes: ending what it records failed: {type(e).__name__}: {e}"
            jsonlog.event(_LOG, logging.ERROR, "recording_end_failed", why)


def _close_run(live, s) -> None:
    with s.runner.lock:
        end = locked(live, CLOSED, False, session=s) if _runs(live) else None
    if end is not None:
        _finish(live, s, end, CLOSED)


def _runs(live) -> bool:
    return live.trials.trial is not None or live.recs.recording is not None


def after(live, end, why: str | None, session=None) -> None:
    """hold's part after the runner's lock: the end of the run (`_finish`), the watchdog's word."""
    s = live.snapshot()[0] if session is None else session
    _finish(live, s, end, why)
    if why is not None:
        s.log.add("watchdog_hold", why=why)
        live._out({"type": "error", "hold": drives_on(s), "message": f"holding: {why}"})


def _finish(live, s, end, why: str | None) -> None:
    """What `locked` took off (`end`): the trial's finish (its own thread), the recording's save, made also when the finish fails."""
    played, tr, mt, mark, sig, kind, trial_done, rec, bal, moved = end
    realmove.pin_unfinished(live.idle, moved)
    ended = played or why or "stopped"  # (a script's own end, when it had one)
    try:
        if tr is not None:
            ended = "done" if trial_done else why or "stopped"
            loop = s.runner.since(mark)
            overrun = loop["overruns"] / max(1, loop["ticks"])
            test = None if mt is None else mt.tested(ended)
            if rec is not None and mt is not None:
                _keep_ball(rec, mt, bal, test)  # (before save_soon below)
            # The finish (judge, the Ladder's F_FULLFSYNC: up to ~260 ms measured) runs on its own thread, so a Stop that
            # called hold (on the StopQueue thread) is not delayed by it. Its evidence message follows when it is written.
            seen_mm = None if bal is None else bal.size.other
            realmodes.start_finisher(
                live,
                live.end.guarded(
                    lambda: realmodes.finish_trial(live, tr, mt, ended, sig, kind, overrun, seen_mm, test),
                    "trial-finish",
                ),
            )
    finally:
        if rec is not None:
            runfiles.save_soon(live, rec, ended)


def _keep_ball(rec, mt, bal, test: dict | None) -> None:
    """What the trial's meter `mt` has of the ball, and of its ball test, into the tape's header and the document's meta."""
    read = {} if bal is None or bal.read_mm is None else {"radius_mm": round(bal.read_mm, 2)}
    rec.meta["ball"] = {**mt.ball(), **read}
    if test is not None:
        rec.meta["test"] = test


def drives_on(s) -> bool:
    """Every drive holds, as the board last said: a watchdog's hold is also told when the machine lost its power."""
    try:
        return set(s.machine.status().drives) == {"on"}
    except LinkError:
        return False


def mode_state(live, h) -> tuple:
    """The watchdog's reading under the runner's lock: (who started it, the lease lost, the mode, a run, the run over, the trial over)."""
    by = live.started_by
    lost = by is not None and live.lease.holder != by and not isinstance(h.mode, Hold)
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


def _level_first(s, meter, lost: bool, running: bool, trial_over: bool) -> tuple[bool, bool]:
    """(lease lost, trial over) as the watchdog is to act on them. A Balance that is to end (its trial's time is up, or its page left) first puts the
    ball down on a level plate (host/session/modes.py `end`: within END_S and the time the tilt takes back; #947, #1923: held where it was, or level at
    once, the ball rolled off) and is neither until it is there: the watchdog comes back to it. Not with the pose lost (no tick asks a mode for a pose
    then); a Stop, a guard trip and a machine that left `on` do not wait. The trial's `meter` scores nothing of it. Why it ends is settled when it begins to (`left`):
    a lease that moves on or comes back meanwhile changes nothing. Under the runner's lock."""
    h, m = s.host, s.host.mode
    if not isinstance(m, Balance) or not (m.ending or trial_over or (lost and not running)):
        return lost, trial_over
    if not m.ending:
        if h.lost is not None:
            return lost, trial_over
        m.end()
        m.left = lost and not trial_over
        s.log.add("put_down")  # (in the tape: bench/ballrun.py measures from the centre from here on)
        if meter is not None:
            meter.close(h.t)
    return (m.left, trial_over) if m.levelled or h.lost is not None else (False, False)


def _new_trip(run) -> str | None:
    """A guard trip the watchdog has not held on yet (under the runner's lock): its why, once per trip; None: none new."""
    n = run.trips
    if n == run.trips_held:
        return None
    run.trips_held = n
    return run.tripped or "a runtime guard stopped the drives"


@runtime_checkable
class _ReportsAbandons(Protocol):
    """A machine whose real-time core says when it abandoned the motion in hand (the rtcore machine, #1525); the frozen Python runner's does not."""

    def take_abandon(self) -> Abandon | None: ...


@runtime_checkable
class _LoadsTrajectories(Protocol):
    """A runner that names the trajectories it loads (RtRunner, #1525)."""

    def traj_id_of(self, mode: object) -> int | None: ...


def daemon_dropped(machine, runner, mode) -> str | None:
    """The run `mode` ended by the daemon (#1525): its why, once; None: none. A Go is marked dropped, so its verdict says `dropped` with the
    daemon's reason (realmove.ended) instead of running out its time and reading `short`. Only the abandon of `mode`'s own trajectory ends it:
    the id it names is the one the runner loaded `mode` under (RtRunner.traj_id_of), so an abandon read late never ends a later run, and a
    stream's (no id) is only the machine's log row. Each abandon is taken once, read or not. Under the runner's lock."""
    if not isinstance(machine, _ReportsAbandons) or (got := machine.take_abandon()) is None:
        return None
    if not isinstance(runner, _LoadsTrajectories) or got.traj_id is None or runner.traj_id_of(mode) != got.traj_id:
        return None
    if isinstance(mode, realmove.Go):
        mode.dropped = got.why
        if mode.recovery_epoch is not None:
            zeros.end_turns_proven(machine)
    return f"the daemon dropped the motion: {got.why}"


def broken(s, trip: str | None, cut: bool, by=None, since: int | None = None, mode=None) -> str | None:
    """Why a motion is over before its end: a guard trip (host/served/rtrun.py on_telemetry: drives stopped, the host in Hold, #417 review r1),
    the G474's host-silence hold while a run is on (`by`: who started it; SC3 #1199), or the machine no longer `on` (a fault, the supply, a
    reboot: #870). None: none. The hold abandons a run installed before it began (`since`: the hold the G474 said was live at the install,
    RealLive.started_hold) or whose MOTION was refused (the runner put the host in Hold); a run asked for during the hold is that explicit
    request, so it is the runner's to end the hold with its MOTION (rtrun.py `_resume`), not the watchdog's to abandon."""
    if trip is not None:
        return f"guard trip: {trip}"
    if by is not None and (held := s.machine.motion_hold()) is not None and (held != since or isinstance(mode, Hold)):
        return f"the G474 holds after a host silence (hold {held}): the motion is abandoned, and a new motion ends the hold"
    if not cut:
        return None
    st = s.machine.status()
    return f"because the machine left `on`: {st.fault or st.state}"


def camera_lost(live, s) -> str | None:
    """Why the trial under way ends for its camera: the camera stopped, and the tick has stopped the trial's mode for it (realsensor.py poll_sensor), before
    its time or while it put the ball down. None: none. Its end lets go of the broken view, so the next look or run opens a new one (#1970). Under the
    runner's lock."""
    camera = s.runner.sensor
    if live.trials.trial is None or camera is None or camera.fault is None or not isinstance(s.host.mode, Hold):
        return None
    return f"the camera stopped: {camera.fault}"


def _cut_short(live, s, mode) -> str | None:
    """Why what runs in `mode` ends in this pass, and not as it was to: the daemon dropped it, its commands came late, its camera stopped. All three are
    asked in every pass: the first two are told once. None: none. Under the runner's lock."""
    dropped, late = daemon_dropped(s.machine, s.runner, mode), s.runner.command_age.take(mode)
    return dropped or late or camera_lost(live, s)


def go_over(live, s, go: realmove.Go, by, lost: bool, trial_over: bool) -> None:
    """The watchdog's pass on a Go that has run its length. A park's is released at the park pose (realpark.settle; before `lost`: a page that asked
    to park and left still gets it parked). A move is held where the plate has arrived (realmove.settle, #1536), the page that left told so; a move
    under a trial that is over is held at once, as any trial's end is."""
    live._finishing = None
    if go.park:
        realpark.settle(live, s, go)
        return
    why = f"page #{by} no longer leads (the lease is {live.lease.holder})" if lost else None
    if trial_over:
        live.hold(why)
    else:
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


def watch(live) -> None:
    """One pass of the watchdog, on the session as it is now: a demote or a relink's adoption swaps it (a sim reset, a replug); a host
    read once at the thread's start was the old session's after that (a finished move never held, a lost lease never seen: #351)."""
    s, sp = live.snapshot()
    try:
        with s.runner.lock:
            by, lost, m, running, over, trial_over, cut = mode_state(live, s.host)
            recovery_end, recovery_why = _recovery_hold_locked(live, s, sp, m)
            trip = _new_trip(s.runner)
            short = _cut_short(live, s, m)
            lost, trial_over = _level_first(s, live.trials.meter, lost, running, trial_over)
            s.drive_hold.watch(s.host, s.clock.now())
        if recovery_end is not None:
            live.hold_after(recovery_end, recovery_why, session=s)
            return
        if (
            why := broken(s, trip, cut, by, live.started_hold, m) or short
        ) is not None:  # the run, trial and lease end here as any hold ends them, the recording saved and told why
            live._finishing = None
            live.hold(why)
        elif (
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
            go_over(live, s, m, by, lost, trial_over)
        elif lost:
            live._finishing = None
            live.hold(f"page #{by} no longer leads (the lease is {live.lease.holder})")
        elif trial_over:
            live.hold()
        elif over:  # a script that has run its length: held at home, the recording (if any) written
            live._finishing = None
            live.hold(label=None)
        realsessionrec.watch(live)
        calcurrent.expire(live, isinstance(m, Hold))
        live.idle.watch()
    except Exception as e:  # noqa: BLE001 the check failed: the safe side, a Hold, and told; the thread goes on
        live._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
        live.hold(f"the watchdog failed ({type(e).__name__}): holding")
    _journal_unjudged(live, s)
