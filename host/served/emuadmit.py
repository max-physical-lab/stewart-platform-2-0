"""The emulated machine's admission while its time is paused: sim.pause is acted on at admission (the command thread may be waiting
behind a slow command). While paused only the rows a paused simulation takes go (verbs.taken), and one of them that drives (Stop, Release)
ends the pause first: it must reach the drives, and a paused emulator's firmware does not run. A real machine's time is the world's: none
of this (host/emu/emutime.py)."""

from __future__ import annotations

from hwc.serve.verbs import EMU
from host.contract.verbtable import VERBS as verbs
from hwc.serve.control.admission import ACTED


def admit(live, msg) -> bool | str:
    """After the common admission (host/session/policy.py admit_common): True (queue it) or ACTED (a pause: done); ValueError: refused (why)."""
    clock, key = live.session.clock, live.policy.key(msg)
    if key in live.policy.pausing:
        if not isinstance(msg.get("on"), bool):
            raise ValueError("on is true or false")
        clock.pause(msg["on"])
        return ACTED
    if clock.scale > 0:
        return True
    if key not in verbs.taken(EMU):
        raise ValueError("the simulation is paused: Resume first")
    if (v := verbs.find(msg)) is not None and v.drives:
        clock.pause(False)  # (Stop and Release are never held back by a pause)
    return True
