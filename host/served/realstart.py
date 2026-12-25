"""How a motion takes the served machine (host/served/reallive.py RealLive.drive): the one way in, for a move, a park, a script, a stream and a ball trial.

1. Under the runner's lock: the start's checks, and what runs gives way (realhold.make_way): the machine holds.
2. Without the lock: the daemon is made ready for the mode (host/served/orders.py `ready`), for as long as that takes. A Stop comes in as at any hold.
3. Under the lock: the checks again, what goes in with the mode (its recording, its trial), and the daemon is told to start.
4. Without it: the daemon's answer.
A start that is refused or fails from 2 on leaves a hold: what went in is out again (`_failed`), and whoever asked is told why."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from host.base.refused import refused_for
from host.cal import zerogate
from host.rules import zeros
from host.safety import certify
from host.session.scriptrun import ScriptRun

from . import realhold, realmodes, realmove, realrecord, realsessionrec


def start(
    live,
    page,
    mode: Any,
    recording: realrecord.ServedRecording | None,
    since,
    work: certify.Work,
    action: str,
    rate_deg_s: float | None,
    trial: Callable[[], None] | None,
) -> None:
    """`mode` is the host's from now, under the lease of `page`, and `recording` taps the host from the same tick. `since` (the setpoint the start was
    certified from) and `work` are what the checks look at (RealLive.check_install), `action` and `rate_deg_s` what the drive gate judges. `trial`
    puts in what a trial has beside its mode."""
    s, _ = live.snapshot()
    h, orders = s.host, s.runner.orders
    what = "park" if isinstance(mode, realmove.Go) and mode.park else mode.label

    def check() -> None:
        live.check_install(s, page, work, since)
        if (why := zerogate.drive_gate(live, installing=True, action=action, rate_deg_s=rate_deg_s)) is not None:
            raise refused_for("not run", why)
        zerogate.arm_home_recovery(live, s, mode, action)
        realmodes.refuse_second_tap(live, recording)

    def go_in() -> None:
        if isinstance(mode, ScriptRun):
            mode.rebase(
                s.runner.next
            )  # (it starts at the next tick, not at the one it was built at: no first step along its way)
            if recording is not None:
                # the routine's own time 0, host s, and its length: the recording's windows are cut from it (after the way home), and a playback's
                # frames say how far into it they are
                recording.meta["script_t0"] = mode.t0 + mode.home.T
                recording.meta["script_T"] = mode.script.duration
        if recording is not None:
            realsessionrec.yield_auto(live, recording, given)
            log = (
                None if trial is None else s.log
            )  # (a trial's tape has its orders and pushes: bench/ballrun.py reads them)
            recording.attach(h, s.machine, s.runner, log=log, camera=realrecord.camera_of(live), ball=s.ball)
            live.recs.recording = recording
        if trial is not None:
            trial()

    with realsessionrec.handover(live, s) as given:
        with s.runner.lock:
            check()
            realhold.make_way(live, s, f"a {what} took its place", given)
        try:
            ready = orders.ready(mode)
            with s.runner.lock:
                check()
                sent = orders.install(ready, go_in)
                live.started_by, live.started_hold = page, ready.board_hold
                if isinstance(mode, realmove.Go):
                    live.jobs.placed(mode, s)
            orders.started(mode, sent)
        except Exception as e:
            _failed(live, s, mode, str(e), given)
            raise


def _failed(live, s, mode, why: str, given: list) -> None:
    """The start of `mode` failed for `why`: the machine holds, and what had gone in with it ends as at any hold. A camera recovery whose start was sent has
    used up its proof: whether the daemon played it is not known."""
    with s.runner.lock:
        if s.host.mode is mode:
            if isinstance(mode, realmove.Go):
                mode.dropped = why
            if zeros.recovering(mode):
                zeros.end_turns_proven(s.machine)
        realhold.make_way(live, s, f"its start failed: {why}", given)
