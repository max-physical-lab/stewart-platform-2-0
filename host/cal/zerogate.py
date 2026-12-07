"""The zeros gate: a zero-dependent act (enable, a move that drives, a script) is refused while the machine's zeros may have a whole turn wrong
(`zeros_unverified`, the safety bound of host/calrun/zerocheck.py). A zero that is safe but not yet verified to its accuracy
(`zeros_accuracy`) is not refused: the check is asked for, and the flag shows until a near-home still clears it. The check is asked for from the
vision thread, which falls back to the plate IMU for the safety bound when it takes no still (camd down, the dark)."""

from __future__ import annotations


def gate(live) -> str | None:
    """Why a zero-dependent act (enable, a move that drives, a script) is refused now, or None. Asks for the check when camd is up; the
    refusal names what is missing when it is not."""
    m = live.session.machine
    why = m.zeros_unverified
    if why is None:
        kick(live)
        return None
    kick(live)
    if live.vision is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; the hub checks them itself (a camera still, or without one the plate IMU, which moves each leg a few degrees)"


def kick(live) -> None:
    """Ask the vision thread for the check while either flag holds; a busy thread takes the next ask."""
    vc = live.vision
    m = live.session.machine
    if vc is None or (m.zeros_unverified is None and m.zeros_accuracy is None):
        return
    try:
        vc.check_zeros()
    except ValueError:  # (busy: the next gate or the next job asks again)
        pass
