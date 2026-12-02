"""The script verbs of the crank-level rig, and pause and resume on either rig: `script` (a run), `stopScript` and `script{action: pause |
resume}`. The command table (host/served/realcmd.py) starts and stops the platform's own scripts (host/served/realscripts.py) and sends the
rest here, so this module never reaches up to the served platform.
"""

from __future__ import annotations

from host.cranklevel import rigverbs
from host.contract import verbs
from host.session.backends import rig_kind_of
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


def stop_script(live, page, msg: dict) -> None:
    """`stopScript` on the crank-level rig: whatever drives the legs (a run, a move, a stream) holds where the machine is; nothing driving is
    refused (Engine.script_stop)."""
    with live.crank.lock:
        try:
            drove = live.crank.settle_trim()  # before the drop: the zero the trim applied, under the same lock as the Stop (never raises)
        finally:
            ran = live.crank.script_stop("the script was stopped")  # the drop is never skipped (round 7 P5)
        if not ran and not drove:
            raise ValueError("Stop: no script is running")
        live.crank.settle_refusal()  # a zero that was not saved: said after the Stop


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
