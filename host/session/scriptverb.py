"""The script verbs of the crank-level rig, and pause and resume on either rig: `script` (a run), `stopScript` and `script{action: pause |
resume}`. The command table (host/served/realcmd.py) starts and stops the platform's own scripts (host/served/realscripts.py) and sends the
rest here, so this module never reaches up to the served platform.
"""

from __future__ import annotations

import threading

from host.cranklevel import rigverbs
from host.contract import verbs
from host.session.backends import rig_kind_of
from host.session.powerverb import STOP_WAIT_S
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
        raise ValueError("script: record is the platform's; the crank-level rig's runs are filed by the engine (runs_dir)")
    epoch = live.admitted_epoch()  # (a Stop admitted after this command voids the run, even when it waited on the lock: check_stop)
    with live.crank.lock:
        live.stops.check(epoch)
        live.crank.note = rigverbs.script(live.crank, msg)
        live.stops.thaw_if_no_stop(epoch)  # a drive's install: the freeze of a Stop before it is thawed (round 11 #136)


def _stop_script_locked(live) -> None:
    """The stop under the engine's lock: the trim's settle, then the drop (never skipped), then the refusal of a zero that was not saved."""
    try:
        drove = live.crank.settle_trim()  # before the drop: the zero the trim applied, under the same lock as the Stop (never raises)
    finally:
        ran = live.crank.script_stop("the script was stopped")  # the drop is never skipped (round 7 P5)
    if not ran and not drove:
        raise ValueError("Stop: no script is running")
    live.crank.settle_refusal()  # a zero that was not saved: said after the Stop


def stop_script(live, page, msg: dict) -> None:
    """`stopScript` on the crank-level rig: whatever drives the legs (a run, a move, a stream) holds where the machine is; nothing driving is
    refused (Engine.script_stop). The engine's lock is waited for at most STOP_WAIT_S (round 10 B2): a zero holding it hands the stop to a
    thread, the Stop's token held until the stop is applied (given back there), and the handler returns at once."""
    lock = live.crank.lock
    if lock.acquire(timeout=STOP_WAIT_S):
        try:
            _stop_script_locked(live)
        finally:
            lock.release()
        return
    live.stops.take_token()  # the thread's own: pending until the stop is applied (it gives it back)
    try:
        threading.Thread(target=live._guarded(lambda: _stop_script_later(live), "crank-stop-script"), daemon=True,
                         name="crank-stop-script").start()
    except BaseException:  # a thread that did not start applies nothing: its token goes back and the Stop's error propagates
        live.stops.give_token()
        raise


def _stop_script_later(live) -> None:
    """The deferred stop: applied when the zero's lock frees; a refusal ("no script is running") is said to the page (this thread answers no call)."""
    try:
        with live.crank.lock:
            _stop_script_locked(live)
    except ValueError as e:
        live._out({"type": "error", "message": str(e)})  # (the power verb's deferred refusal's shape)
    finally:
        live.stops.give_token()


def _pause(live, rig: str, action: str) -> None:
    if rig == verbs.CRANK:
        with live.crank.lock:
            live.crank.note = rigverbs.script_action(live.crank, action)
        return
    with live.session.runner.lock:  # the platform's run: its one clock (host/session/scripts.py Progress)
        run = live.session.host.mode
        if not isinstance(run, ScriptRun):
            raise ValueError(f"script {action}: no script is running")
        run.progress.want = action == "resume"
