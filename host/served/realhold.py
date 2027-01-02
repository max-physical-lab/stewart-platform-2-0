"""The served machine's hold (host/served/reallive.py RealLive.hold): the host holds where it is, in two parts. `locked` is the part under the
runner's lock (the mode, the label, the trial's and recording's hand-over); `after` is the part after it (the
trial's finish on its own thread, the recording's save, the watchdog's word; which hold it asks for: host/served/realwatch.py). A run
(a trial, its camera, its recording) ends here and nowhere else: `make_way` when a mode takes its place, `close` when its session goes. Functions
over the served machine (`live`), so RealLive stays under the 500-line rule."""

from __future__ import annotations

from functools import partial
import logging

from hwc.ops import jsonlog
from hwc.motor.linkvocab import LinkError
from hwc.serve.machine.modes import at_rest, cut
from host.session.modes import Balance
from host.session.scriptrun import ScriptRun

from . import realmodes, realmove, realsessionrec, runfiles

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
    kind = sp.kind if tr is not None else ""
    live.trials.trial = live.trials.meter = None
    cam, live.trials.camera = live.trials.camera, None
    if cam is not None:
        cam.release()  # (the camera's subscription closes with the trial: camd takes its camera back to the board rate, #550; it never waits)
    if mt is not None:
        mt.close(s.host.t)
    trial_done = _trial_done(tr, mt, m, s.host.t, why)
    cut(s.host, why)
    s.runner.orders.hold(
        label
    )  # (braked to rest from the command's velocity: #347; the label with it, under the one lock, #199)
    live.started_by = None
    rec, live.recs.recording = live.recs.recording, None
    if rec is not None:
        rec.detach()  # (under the tick's lock: no tick is half through the tap)
    # After the Hold is in: stopping never waits on the verdict. Still under the lock, so no frame shows the Hold without it.
    moved = _moved(s, m, stopped)
    if moved is not None:
        live.idle.moved = moved
    _job_ended(live, s, m, moved, stopped)
    return played, tr, mt, mark, kind, trial_done, rec, m if isinstance(m, Balance) else None, moved


def _trial_done(trial, meter, mode, t, why) -> bool:
    """A Stop after the deadline cannot turn a blind return into a completed trial."""
    if isinstance(mode, Balance) and mode.level_reason is not None:
        return False
    return trial is not None and trial.over(t) and why is None and not (meter is not None and meter.cut)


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


def make_way(live, s, why: str, given: list) -> None:
    """What drives `s`, or records its run, ends for `why` as at a hold, under the runner's lock: a start whose checks have passed takes its place, or has
    just failed (host/served/realstart.py). Its verdict and its tape are made once the lock is let go (`given`: realsessionrec.handover)."""
    if _runs(live) or not at_rest(s):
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
    played, tr, mt, mark, kind, trial_done, rec, bal, moved = end
    realmove.pin_unfinished(live.idle, moved)
    ended = played or why or "stopped"  # (a script's own end, when it had one)
    try:
        if tr is not None:
            ended = "done" if trial_done else why or "stopped"
            if trial_done and bal is not None and bal.rolling:
                ended = "still rolling"  # (the plate went to rest with the ball rolling on it: host/session/modes.py `_end_rest`)
            loop = s.runner.since(mark)
            overrun = loop["overruns"] / max(1, loop["ticks"])
            test = None if mt is None else mt.tested(ended)
            if rec is not None and mt is not None:
                _keep_ball(rec, mt, bal, test)  # (before save_soon below)
            # The finish (the verdict, the ball's size on the disk with a full sync) runs on its own thread, so a Stop that
            # called hold (on the StopQueue thread) is not delayed by it. Its message follows.
            seen_mm = None if bal is None else bal.size.other
            live.trials.finishes.run(
                live.end.guarded(
                    lambda: realmodes.finish_trial(live, tr, mt, ended, kind, overrun, seen_mm, test),
                    "trial-finish",
                )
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
