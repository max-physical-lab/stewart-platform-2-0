"""The zeros gate: a zero-dependent act (enable, a move that drives, a script) is refused while the machine's zeros are doubted: by a real doubt
(`zeros_unverified`) or an injected one (`zeros_injected`; host/machine/machine.py zeros_refusal). Only a camera still trusts a zero (host/calrun/
zerocheck.py, or the board vision calibration), and only a real doubt: an injected one is lifted by calrun.zeros.clear alone. The check is asked
for from the vision thread; with no camera still it falls back to the plate IMU, which can refuse a zero but never trust one (camd down, the dark)."""

from __future__ import annotations

from host.machine.machine import zeros_refusal
from host.safety.powerrules import HELD_HINTS, held_code


def gate(live) -> str | None:
    """Why a zero-dependent act (enable, a move that drives, a script) is refused now, or None. Asks for the check when camd is up; the
    refusal names what is missing when it is not."""
    m = live.session.machine
    why = zeros_refusal(m.zeros_unverified, m.zeros_injected)
    if why is None:
        return None
    if m.zeros_unverified is None:  # an injected doubt: its refusal names calrun.zeros.clear, the only lift; no check lifts it
        return why
    kick(live)
    if live.vision is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; the hub checks them itself (a camera still, or without one the plate IMU, which moves each leg a few degrees)"


def drive_gate(live) -> str | None:
    """Why a verb that moves the plate is refused now, or None: an Enable hold stands (a whole turn or a calibration write in doubt: the power rules
    refuse Enable for it in the same words, and a plate already on must not move either), else `gate`. Every driving verb asks here (SC9, #1110)."""
    if (held := live.session.machine.hold_enable) is not None:
        return f"{held}; {HELD_HINTS[held_code(held)]}"
    return gate(live)


def kick(live) -> None:
    """Ask the vision thread for the check while the zeros are doubted; a busy thread takes the next ask."""
    vc = live.vision
    if vc is None or live.session.machine.zeros_unverified is None:
        return
    try:
        vc.check_zeros()
    except ValueError:  # (busy: the next gate or the next job asks again)
        pass
