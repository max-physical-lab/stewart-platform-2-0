"""The script verbs, one handler each (P1.14b2; docs/unify-plan/12 §3.3): `script` (a run; its pause and resume) and `stopScript`.

The backend is the machine and rig the live object is served on: the simulated machine (host/commands.py's session: a certified run on
the sim's host), the real platform (host/realscripts.py) or the crank-level rig (host/rigverbs.py, the engine's lock). The two command
tables (host/commands.py for sim, host/realcmd.py for real) call these and nothing else for these verbs.
"""

from __future__ import annotations

from . import realscripts, rigverbs, verbs
from .host import Hold
from .scripts import SCRIPTS, ScriptRun

SIM = "sim"


def where(live) -> tuple[str, str]:
    """(machine, rig): a sim live has no rig_kind (host/reallive.py sets it on a real one); a real live's crank is its Engine."""
    if getattr(live, "rig_kind", None) is None:
        return SIM, verbs.PLATFORM
    return "real", verbs.CRANK if live.crank is not None else verbs.PLATFORM


def script(live, page, msg: dict) -> None:
    """`script{name | traj.., record?}`, or `script{action: pause | resume}`. Refused (ValueError) before anything changes."""
    machine, rig = where(live)
    action = msg.get("action")
    if action in ("pause", "resume"):
        _pause(live, machine, rig, action)
    elif machine == SIM:
        _sim_run(live, page, msg)
    elif rig == verbs.CRANK:
        if msg.get("record") is not None:
            raise ValueError("script: record is the platform's; the crank-level rig's runs are filed by the engine (runs_dir)")
        with live.crank.lock:
            live.crank.note = rigverbs.script(live.crank, msg)
    else:  # the platform's (a recorded one is taken before this, by realcmd.record)
        realscripts.start(live, page, msg.get("name"), msg)


def stop_script(live, page, msg: dict) -> None:
    """`stopScript`: a running script ends in a Hold where the machine is; nothing running is refused."""
    machine, rig = where(live)
    if machine == SIM:
        h = live.host
        if not isinstance(h.mode, ScriptRun):
            raise ValueError("Stop: no script is running")
        live.plant.wrench[:] = 0
        h.mode = Hold(h.setpoint)
    elif rig == verbs.CRANK:
        with live.crank.lock:
            live.crank.script_stop("the script was stopped")
    else:
        realscripts.stop(live)


def _pause(live, machine: str, rig: str, action: str) -> None:
    if machine == SIM:
        raise ValueError(f"script {action}: the simulated script does not pause")
    if rig == verbs.CRANK:
        with live.crank.lock:
            live.crank.note = rigverbs.script_action(live.crank, action)
        return
    with live.session.runner.lock:  # the platform's run: its one clock (host/scripts.py Progress)
        run = live.session.host.mode
        if not isinstance(run, ScriptRun):
            raise ValueError(f"script {action}: no script is running")
        run.progress.want = action == "resume"


def _sim_run(live, page, msg: dict) -> None:
    name = msg["name"]
    if name not in SCRIPTS:
        raise ValueError(f"script {name!r}: one of {list(SCRIPTS)}")
    if live.mode != "script":
        live._set_mode("script", page)
    live._certified(page, "script", {"script": name}, live.plant.home, lambda pts: _sim_start(live, name, pts))


def _sim_start(live, name: str, points) -> None:
    """A Script run on the sim, its way home certified (`points`): home, then the trajectory."""
    from .plan import plan_path  # noqa: PLC0415 (host/plan.py loads the simulator's dynamics: the sim's planner only)
    h = live.host
    home = plan_path(live.motion.planner, live.rate, [h.setpoint, *points[1:]], 0.5)
    live.plant.wrench[:] = 0  # a push of the script this one replaces ends with it
    run = h.mode = ScriptRun(name, home, live.runner.next)
    if run.script.push:
        from . import world  # noqa: PLC0415 (the sim's world: the real path never loads it, host/commands.py's rule)
        world.script_push(live.runner, run, lambda: live.host.mode is run)
