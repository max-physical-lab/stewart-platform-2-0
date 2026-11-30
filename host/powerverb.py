"""The power verb's one handler (P1.14b2; docs/unify-plan/12 §3.2): enable, release, stop, clear, reboot, and recover (the crank-level rig's
ladder). The backend is the rig (host/backends.py rig_of): the crank-level rig (host/cranklevel/rigverbs.py power, under the engine's lock) or the
platform (host/served/realsession.py Session.power: the rules of host/safety/powerrules.py before the machine). Every verb but Enable ends what drove the machine, whether or not the G474 took it (the host
holds where it is): the platform's hold after the action, never a mode still running toward a target.
"""

from __future__ import annotations

from .cranklevel import rigverbs
from .link import wire
from .safety import powerrules
from .backends import rig_of


def power(live, msg: dict) -> None:
    action = msg.get("action")
    rig = rig_of(live)
    if action == "recover":
        if rig != powerrules.CRANK:
            raise ValueError("power recover: this machine is not a crank-level rig")
        with live.crank.lock:
            live.crank.note = rigverbs.run(live.crank, "recover", msg)
        return
    force, leg = msg.get("force") is True, msg.get("leg")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if rig == powerrules.CRANK:  # the crank-level rig: its engine's own enable, release, stop (host/cranklevel/rigverbs.py power)
        with live.crank.lock:
            rigverbs.crank_power(live.crank, action, leg, force=force)
        return
    try:
        live.session.drive_power(action, force=force, leg=leg)
    finally:
        if action != "enable":
            live.hold()
