"""The power verb's one handler: enable, release, stop, clear, reboot, and recover (the crank-level rig's
ladder). The backend is the rig (host/session/backends.py rig_kind_of): the crank-level rig (host/cranklevel/rigverbs.py power, under the engine's lock) or the
platform (host/served/realsession.py Session.power: the rules of host/safety/powerrules.py before the machine). Every verb but Enable ends what drove the machine, whether or not the G474 took it (the host
holds where it is): the platform's hold after the action, never a mode still running toward a target.
"""

from __future__ import annotations

from host.cranklevel import rigverbs
from host.link import wire
from host.cal import zerogate
from host.safety import powerrules
from host.session.backends import rig_kind_of


def power(live, msg: dict) -> None:
    action = msg.get("action")
    rig = rig_kind_of(live)
    if action == "recover":
        if rig != powerrules.CRANK:
            raise ValueError("power recover: this machine is not a crank-level rig")
        epoch = live.admitted_epoch()  # (a Stop admitted after this command voids the recovery, even when it waited on the lock: check_stop)
        with live.crank.lock:
            live.check_stop(epoch)
            live.crank.note = rigverbs.run(live.crank, "recover", msg)
        return
    leg = msg.get("leg")
    if action == "enable" and (why := zerogate.gate(live)) is not None:  # a re-zero's zeros are checked by a still first (host/calrun/zerocheck.py)
        raise ValueError(f"enable: {why}")
    if action not in wire.ACTIONS:
        raise ValueError(f"power: {action!r}: one of {wire.ACTIONS}")
    if rig == powerrules.CRANK:  # the crank-level rig: its engine's own enable, release, stop (host/cranklevel/rigverbs.py power)
        with live.crank.lock:
            if action == "stop":  # the trim's zero settles to what the machine applied, in the Stop's own lock section (calwrites.settle_trim)
                live.crank.settle_trim()
            rigverbs.crank_power(live.crank, action, leg)
        return
    try:
        live.session.drive_power(action, leg=leg)
    finally:
        if action != "enable":
            live.hold()
