"""The zeros gate: a zero-dependent act (enable, a move that drives, a script) is refused while the machine's zeros are unverified after a
re-zero (host/calrun/zerocheck.py verifies them). The check is asked for from the vision thread when camd is up."""

from __future__ import annotations


def gate(live) -> str | None:
    """Why a zero-dependent act (enable, a move that drives, a script) is refused now, or None. Asks for the check when camd is up; the
    refusal names what is missing when it is not."""
    why = live.session.machine.zeros_unverified
    if why is None:
        return None
    kick(live)
    if live.vision is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; the hub takes the check still itself"


def kick(live) -> None:
    """Ask the vision thread for the check when the machine is unverified; a busy thread takes the next ask."""
    vc = live.vision
    if vc is None or live.session.machine.zeros_unverified is None:
        return
    try:
        vc.check_zeros()
    except ValueError:  # (busy: the next gate or the next job asks again)
        pass
