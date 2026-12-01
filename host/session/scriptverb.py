"""The script verbs, one handler each: `script` (a run; its pause and resume) and `stopScript`.

The backend is the rig the machine is served as: the platform (host/served/realscripts.py) or the crank-level rig (host/cranklevel/rigverbs.py, the
engine's lock). The command table (host/served/realcmd.py) calls these and nothing else for these verbs.
"""

from __future__ import annotations

from host.served import realscripts
from host.cranklevel import rigverbs
from host.contract import verbs
from host.session.backends import rig_kind_of
from host.session.scriptrun import ScriptRun


def script(live, page, msg: dict) -> None:
    """`script{name | traj.., record?}`, or `script{action: pause | resume}`. Refused (ValueError) before anything changes."""
    rig = rig_kind_of(live)
    action = msg.get("action")
    if action in ("pause", "resume"):
        _pause(live, rig, action)
    elif rig == verbs.CRANK:
        if msg.get("record") is not None:
            raise ValueError("script: record is the platform's; the crank-level rig's runs are filed by the engine (runs_dir)")
        with live.crank.lock:
            live.crank.note = rigverbs.script(live.crank, msg)
    else:  # the platform's (a recorded one is taken before this, by realcmd.record)
        realscripts.start(live, page, msg.get("name"), msg)


def stop_script(live, page, msg: dict) -> None:
    """`stopScript`: a running script ends in a Hold where the machine is; nothing running is refused."""
    if rig_kind_of(live) == verbs.CRANK:
        with live.crank.lock:
            live.crank.script_stop("the script was stopped")
    else:
        realscripts.stop(live)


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
