"""The Stewart's emulated machine under hwc.serve.machine.emurate's governor: its link clock, and when it rests."""

from __future__ import annotations

from hwc.serve.machine import emurate
from host.session.basicmodes import at_rest

RESTING = (
    "off",
    "on",
    "stopped",
    "fault",
)  # the machine's states that go nowhere by themselves (not booting, enabling, clearing...)


def resting(live) -> bool:
    """No mode, no script or recording, and it rests (a hub that nobody touched sits enabled and held as often as released, or dark and
    waiting for `power motor on`: both are the SIM's normal idle, #589; a claim brings the user's rate back at once, and the power-up's dwell
    then runs at it)."""
    s = live.session
    if s.emulator is None or live.recs.recording is not None or not at_rest(s):
        return False
    return s.status().state in RESTING


class RateGovernor(emurate.RateGovernor):
    def __init__(self, live, idle_s: float = emurate.IDLE_S, k: float = emurate.IDLE_K):
        super().__init__(
            live,
            clock=lambda: live.session.clock if live.session.emulator is not None else None,
            resting=lambda: resting(live),
            idle_s=idle_s,
            k=k,
        )
