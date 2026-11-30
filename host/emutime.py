"""The emulated machine's time: sim.pause and sim.timescale on an emu session act on its link clock (host/link/linkio.py Clock, a file the
emulator's process reads: --clock), so the host's tick and the emulator's world stop together and run at one scale.

A pause is acted on at admission (the command thread may be waiting behind a slow command), as the SIM's is (host/policy.py admit).
While paused only the rows a paused simulation takes go (verbs.taken), and one of them that drives (Stop, Release) ends the pause
first: it must reach the drives, and a paused emulator's firmware does not run. A real machine's time is the world's: none of this."""

from __future__ import annotations

import math

from . import verbs
from .link.linkio import MAX_K
from .policy import ACTED


def admit(live, msg) -> bool | str:
    """After the common admission (host/policy.py admit_common): True (queue it) or ACTED (a pause: done); ValueError: refused (why)."""
    clock, key = live.session.clock, live.policy.key(msg)
    if key in live.policy.pausing:
        if not isinstance(msg.get("on"), bool):
            raise ValueError("on is true or false")
        clock.pause(msg["on"])
        return ACTED
    if clock.scale > 0:
        return True
    if key not in verbs.taken(verbs.EMU):
        raise ValueError("the simulation is paused: Resume first")
    if (v := verbs.find(msg)) is not None and v.drives:
        clock.pause(False)  # (Stop and Release are never held back by a pause)
    return True


def timescale(live, page, msg: dict) -> None:
    """sim.timescale: link seconds per wall second, now or from the resume (0 < k ≤ MAX_K)."""
    k = float(msg["k"])
    if not (math.isfinite(k) and 0 < k <= MAX_K):
        raise ValueError(f"timescale {msg['k']!r}: want 0 < k ≤ {MAX_K:g}")
    live.session.clock.rate(k)


def state(clock) -> dict:
    """The frame's and hello's `paused` and `k` (a real machine's clock: never paused, k 1)."""
    return {"paused": clock.scale == 0, "k": clock.k}
