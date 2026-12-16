"""The script verbs of the crank-level rig, and pause and resume on either rig: `script` (a run), `stopScript` and `script{action: pause |
resume}`. The command table (host/served/realcmd.py) starts and stops the platform's own scripts (host/served/realscripts.py) and sends the
rest here, so this module never reaches up to the served platform.
"""

from __future__ import annotations

import threading

from host.cal import zerogate
from host.cranklevel import rigverbs
from host.contract import verbs
from host.session.backends import rig_kind_of
from host.session.powerverb import STOP_WAIT_S, _after_release
from host.session.scriptrun import ScriptRun


def script(live, page, msg: dict) -> None:
    """`script{name | traj..}` on the crank-level rig, or `script{action: pause | resume}` on either. Refused (ValueError) before anything
    changes."""
    rig = rig_kind_of(live)
    action = msg.get("action")
    if action in ("pause", "resume"):
        _pause(live, rig, action)
        return
    if msg.get("record") is not None:
        raise ValueError(
            "script: record is the platform's; the crank-level rig's runs are filed by the engine (runs_dir)"
        )
    epoch = (
        live.admitted_epoch()
    )  # (a Stop admitted after this command voids the run, even when it waited on the lock: check_stop)
    with live.crank.lock:
        live.stops.check(epoch)
        if (why := zerogate.drive_gate(live)) is not None:  # (the platform's gate: SC9, #1110)
            raise ValueError(f"script: {why}")
        live.crank.note = rigverbs.script(live.crank, msg, epoch)


def _stop_script_locked(live):
    """The stop under the engine's lock: the trim's settle and the drop's state (never skipped), both O(1). Returns (the settle to save, the
    drop's I/O): `_finish_stop` runs them after the lock is released (#254, #267)."""
    try:
        pend = (
            live.crank.settle_trim()
        )  # before the drop: the zero the trim applied, under the same lock as the Stop (never raises)
    finally:
        ran, tail = live.crank.script_stop_state("the script was stopped")  # the drop is never skipped (round 7 P5)
    if not ran and not pend:
        raise ValueError("Stop: no script is running")
    return pend, tail


def _finish_stop(live, pend, tail) -> None:
    """After the engine's lock is released: the drop's I/O (the run's end line), the trim's zero is written (#254), then a zero that was not saved
    is said after the Stop."""
    _after_release(live.crank, pend, tail)
    live.crank.settle_refusal()


def stop_script(live, page, msg: dict) -> None:
    """`stopScript` on the crank-level rig: whatever drives the legs (a run, a move, a stream) holds where the machine is; nothing driving is
    refused (Engine.script_stop). The engine's lock is waited for at most STOP_WAIT_S (round 10 B2): a zero holding it hands the stop to a
    thread, the Stop's token held until the stop is applied (given back there), and the handler returns at once."""
    lock = live.crank.lock
    if lock.acquire(timeout=STOP_WAIT_S):
        try:
            pend, tail = _stop_script_locked(live)
        finally:
            lock.release()
        _finish_stop(live, pend, tail)
        return
    live.stops.take_token()  # the thread's own: pending until the stop is applied (it gives it back)
    try:
        threading.Thread(
            target=live.end.guarded(lambda: _stop_script_later(live), "crank-stop-script"),
            daemon=True,
            name="crank-stop-script",
        ).start()
    except (
        BaseException
    ):  # a thread that did not start applies nothing: its token goes back and the Stop's error propagates
        live.stops.give_token()
        raise


def _stop_script_later(live) -> None:
    """The deferred stop: applied when the zero's lock frees; a refusal ("no script is running") is said to the page (this thread answers no call)."""
    try:
        with live.crank.lock:
            pend, tail = _stop_script_locked(live)
        _finish_stop(live, pend, tail)
    except ValueError as e:
        live._out({"type": "error", "message": str(e)})  # (the power verb's deferred refusal's shape)
    finally:
        live.stops.give_token()


def _pause(live, rig: str, action: str) -> None:
    if rig == verbs.CRANK:
        if action == "resume" and (why := zerogate.drive_gate(live)) is not None:
            raise ValueError(f"script resume: {why}")
        with live.crank.lock:
            live.crank.note = rigverbs.script_action(live.crank, action)
        return
    if action == "resume":
        if (why := zerogate.drive_gate(live)) is not None:
            raise ValueError(f"script resume: {why}")
        live.session.require_on()  # (a resume drives: the machine on and the pose known, as every verb that moves it asks)
    with live.session.runner.lock:  # the platform's run: its one clock (host/session/scriptrun.py Progress)
        run = live.session.host.mode
        if not isinstance(run, ScriptRun):
            raise ValueError(f"script {action}: no script is running")
        run.progress.want = action == "resume"
