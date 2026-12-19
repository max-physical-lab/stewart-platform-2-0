"""The script pause and resume verbs (`script{action: pause | resume}`) on the platform's own script (host/session/scriptrun.py).

The command table (host/served/realcmd.py) starts and stops the saved routines (host/served/realscripts.py) and sends a pause or a resume here.
"""

from __future__ import annotations

from host.cal import zerogate
from host.session.scriptrun import ScriptRun


def pause(live, action: str) -> None:
    """`pause` holds the running script where it stands; `resume` drives on from there. Refused (ValueError) before anything changes."""
    if action == "resume":
        if (why := zerogate.drive_gate(live)) is not None:
            raise ValueError(f"script resume: {why}")
        live.session.require_on()  # (a resume drives: the machine on and the pose known, as every verb that moves it asks)
    with live.session.runner.lock:  # the script's one clock (host/session/scriptrun.py Progress)
        run = live.session.host.mode
        if not isinstance(run, ScriptRun):
            raise ValueError(f"script {action}: no script is running")
        run.progress.want = action == "resume"
