"""The power verb's one handler (P1.14b2; docs/unify-plan/12 §3.2): enable, release, stop, clear, reboot, and recover (the crank-level rig's
ladder). The backend is the machine and rig (host/backends.py where): the sim (its machine, the one rule set of host/safety/powerrules.py on the
sim's view), the crank-level rig (host/rig/rigverbs.py power, under the engine's lock), and the real platform (host/served/realsession.py Session.power,
which runs the same rules before the machine). Every verb but Enable ends what drove the machine, whether or not the G474 took it (the host
holds where it is): the platform's hold after the action, never a mode still running toward a target.
"""

from __future__ import annotations

from .rig import rigverbs
from .link import wire
from .safety import powerrules, powerview
from .backends import SIM, where


def power(live, msg: dict) -> None:
    action = msg.get("action")
    machine, rig = where(live)
    if action == "recover":
        if rig != powerrules.CRANK:
            raise ValueError("power recover: this machine is not a crank-level rig")
        with live.crank.lock:
            live.crank.note = rigverbs.run(live.crank, "recover", msg)
        return
    force, leg = msg.get("force") is True, msg.get("leg")
    if machine == SIM:  # the one rule set (host/safety/powerrules.py): the sim refuses what the real machine's host refuses
        m = live.runner.machine
        act = str(action)
        powerrules.check(act, powerview.view(live.host, m, failed=getattr(live.runner, "failed", None)),
                         powerrules.Ctx("sim", force=force, leg=leg))
        m.power(act)
        return
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if rig == powerrules.CRANK:  # the crank-level rig: its engine's own enable, release, stop (host/rig/rigverbs.py power)
        with live.crank.lock:
            rigverbs.crank_power(live.crank, action, leg, force=force)
        return
    try:
        live.session.drive_power(action, force=force, leg=leg)
    finally:
        if action != "enable":
            live.hold()
