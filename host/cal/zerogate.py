"""The zeros gate: a zero-dependent act (enable, a move that drives, a script) is refused while the machine's zeros are doubted: by a real doubt
(`zeros_unverified`) or an injected one (`zeros_injected`; host/machine/machine.py zeros_refusal). Only a camera still trusts a zero (host/calrun/
zerocheck.py, or the board vision calibration), and only a real doubt: an injected one is lifted by calrun.zeros.clear alone. The check is asked
for from the vision thread; with no camera still it falls back to the plate IMU, which can refuse a zero but never trust one (camd down, the dark)."""

from __future__ import annotations

import time
from typing import Any

from host.link.fwcfg import const
from host.machine.machine import zeros_refusal
from host.safety.powerrules import HELD_HINTS, held_code

HOST_QUIET_S = const("USB_QUIET")  # s: a host silent this long is one the G474 holds against
STALL_HOLD_S = 60.0  # s after such a stall of the host before it may start a motion again (38 REAL sessions: they come in bursts, under load)
# s: a newest read older than this is not one to move on (SC5, #1119). Between the firmware's FW_READ_FRESH (0.1) and FW_USB_QUIET (0.25), with a
# watchdog period (0.05) still to spare. REAL 12-14, drives on, 1.59 M STATUS: age p50 2 ms, p99.99 132 ms, one stretch past 150 ms in 33 min.
READ_STALE_S = 0.15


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
    return f"{why}; the hub takes a camera still itself (the plate IMU can only confirm a doubt, never lift it; nothing moves)"


def drive_gate(live, installing: bool = False) -> str | None:
    """Why a verb that moves the plate is refused now, or None: an Enable hold stands (a whole turn or a calibration write in doubt: the power rules
    refuse Enable for it in the same words, and a plate already on must not move either), a stall, `gate`, or a state not freshly checked (host/calrun/consistency.py). Every
    driving verb asks here (SC9, #1110), and the two install points ask again (`installing`, #1163) for what arose while the way was certified or the
    mode built: under the runner's lock, so from memory alone, nothing read or asked for."""
    m = live.session.machine
    if (held := m.hold_enable) is not None:
        return f"{held}; {HELD_HINTS[held_code(held)]}"
    if installing:
        return stalled(live) or zeros_refusal(m.zeros_unverified, m.zeros_injected) or live.consistency.refusal(live, installing=True)
    return stalled(live) or gate(live) or live.consistency.refusal(live)


def stale(live: Any) -> str | None:
    """Why what the host knows of the real machine is too old to move it on: the newest STATUS was read `lag` late (host/link/lagwatch.py) and
    heard that long ago, both on the link's monotonic clock. An emulated machine's late read is the test computer's load."""
    link = live.session.machine.link
    if live.spec.kind != "real" or link is None:
        return None
    lag, quiet = link.lag, max(0.0, link.clock.now() - link.rx)
    if lag + quiet <= READ_STALE_S:
        return None
    return (
        f"the newest read of the G474 is {(lag + quiet) * 1e3:.0f} ms old (read {lag * 1e3:.0f} ms late, heard {quiet * 1e3:.0f} ms ago), past "
        f"{READ_STALE_S * 1e3:.0f} ms: nothing is moved on it; send it again once the link has caught up (computer load: `jobdesk board`)"
    )


def stalled(live) -> str | None:
    """Why the host is in no state to drive the real machine: its newest read is `stale`, or it stalled past the G474's silence limit in the last
    STALL_HOLD_S (the stall watch's record, host/base/stallwatch.py). An emulated machine's stall is the test computer's load: nothing moves."""
    if (why := stale(live)) is not None:
        return why
    return None if (got := _stall(live)) is None else _stall_why(*got)


def hold_off(live) -> dict | None:
    """What `stalled` refuses for after a stall, as /api/deploy serves it (`hold_off`): the seconds until a driving verb is no longer refused for
    it, and why; None while it is not. jobdesk keeps the bench's holder from starting meanwhile (jobdesk#104: a REAL job that started inside the
    window was refused at its first motion, `move home`). A stale read has no window: it is over when the link has caught up."""
    if (got := _stall(live)) is None:
        return None
    return {"s": round(STALL_HOLD_S - got[1], 1), "why": _stall_why(*got)}


def _stall(live) -> tuple[float, float, str] | None:
    if live.spec.kind != "real":
        return None
    return live.session.runner.stalls.over(HOST_QUIET_S, STALL_HOLD_S)


def _stall_why(ms: float, ago: float, who: str) -> str:
    at = time.strftime("%H:%M:%S", time.localtime(time.time() - ago))
    return (
        f"the host stalled {ms:.0f} ms ({who}) at {at}, {ago:.0f} s ago: the G474 holds past {HOST_QUIET_S * 1e3:.0f} ms of host silence, "
        f"so nothing is started until {STALL_HOLD_S - ago:.0f} s from now (computer load: `jobdesk board`)"
    )


def kick(live) -> None:
    """Ask the vision thread for the check while the zeros are doubted; a busy thread takes the next ask."""
    vc = live.vision
    if vc is None or live.session.machine.zeros_unverified is None:
        return
    try:
        vc.check_zeros()
    except ValueError:  # (busy: the next gate or the next job asks again)
        pass
