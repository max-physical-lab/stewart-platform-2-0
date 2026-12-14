"""The zeros gate: a zero-dependent act (enable, a move that drives, a script) is refused while the machine's zeros are doubted: by a real doubt
(`zeros_unverified`) or an injected one (`zeros_injected`; host/machine/machine.py zeros_refusal). Only a camera still trusts a zero (host/calrun/
zerocheck.py, or the board vision calibration), and only a real doubt: an injected one is lifted by calrun.zeros.clear alone. The check is asked
for from the vision thread; with no camera still it falls back to the plate IMU, which can refuse a zero but never trust one (camd down, the dark)."""

from __future__ import annotations

import time

from host.calrun import consistency
from host.link.fwcfg import const
from host.machine.machine import zeros_refusal
from host.safety.powerrules import HELD_HINTS, held_code
from host.session.basicmodes import at_rest

HOST_QUIET_S = const("USB_QUIET")  # s: a host silent this long is one the G474 holds against
STALL_HOLD_S = 60.0  # s after such a stall of the host before it may start a motion again (38 REAL sessions: they come in bursts, under load)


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
    refuse Enable for it in the same words, and a plate already on must not move either), a stall, `gate`, or an unchecked state (`unseen`). Every
    driving verb asks here (SC9, #1110), and the two install points ask again (`installing`, #1163) for what arose while the way was certified or the
    mode built: under the runner's lock, so from memory alone, nothing read or asked for; freshness is the admission's."""
    m = live.session.machine
    if (held := m.hold_enable) is not None:
        return f"{held}; {HELD_HINTS[held_code(held)]}"
    if installing:
        return stalled(live) or zeros_refusal(m.zeros_unverified, m.zeros_injected)
    return stalled(live) or gate(live) or unseen(live)


def unseen(live) -> str | None:
    """SC6 (#1120): from rest, a motion starts only on a fresh consistency verdict; a stale one is asked for again now. While something already drives
    no host look bounds it (the board does), and where no watch can look nothing could ever refresh it (a re-measure of the IMU itself drives). The
    crank rig has no plate for the watches to judge."""
    if live.crank is not None or not at_rest(live.session):
        return None
    v = live.consistency.view(live.session.machine)
    if v["fresh"] or consistency.blind(live) is not None:
        return None
    consistency.kick(live)
    age = "no watch has agreed yet" if v["age_s"] is None else f"the last agreeing look is {v['age_s']:.0f} s old"
    return f"the encoders, IMU and camera are not freshly checked ({age}, at most {consistency.FRESH_S:.0f} s); a look is asked for: send it again in a moment"


def stalled(live) -> str | None:
    """Why the host is in no state to drive the real machine: it stalled past the G474's silence limit in the last STALL_HOLD_S (the stall watch's
    record, host/base/stallwatch.py). An emulated machine's stall is the test computer's load: nothing moves."""
    if live.spec.kind != "real" or (got := live.session.runner.stalls.over(HOST_QUIET_S, STALL_HOLD_S)) is None:
        return None
    ms, ago, who = got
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
