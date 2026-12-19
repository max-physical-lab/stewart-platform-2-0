"""The zeros gate, for MOTION only (#1559): a move, a stream, a script or a park is refused while the machine's zeros are doubted, by a real doubt
(`zeros_unverified`) or an injected one (`zeros_injected`; host/machine/machine.py zeros_refusal). Enable is never gated by the zeros: an enabled
machine holds where its cranks are, read off the encoders. Every driving verb reaches this through `drive_gate` (the one admission point for motion).
A camera still at rest that puts every leg under SAFE_DEG lifts a whole-turn doubt to the turns-proven state (host/rules/zeros.py); a still near home
verifies the zeros. Only a real doubt is lifted by a still: an injected one by calrun.zeros.clear alone. The check is asked for from the vision
thread; with no camera still the plate IMU can refuse a zero but never trust one (camd down, the dark)."""

from __future__ import annotations

import math
import time
from typing import Protocol, runtime_checkable

import numpy as np

from host.base.fwcfg import const
from host.machine.machine import zeros_refusal
from host.rules.zeros import (
    TurnsProvenHolder,
    end_turns_proven,
    home_cap_deg_s,
    home_refusal,
    proven_permits,
    proven_refusal,
)
from host.rules.planning import NULL_MOVE
from host.safety.accel import crank_path
from host.safety.powerrules import HELD_HINTS, held_code

HOST_QUIET_S = const("USB_QUIET")  # s: a host silent this long is one the G474 holds against
STALL_HOLD_S = 60.0  # s after such a stall of the host before it may start a motion again (38 REAL sessions: they come in bursts, under load)


def gate(live) -> str | None:
    """Why a motion is refused for the zeros now, or None (called by drive_gate only: Enable is not gated by the zeros). Asks for the check when
    camd is up; the refusal names the fix (a still of the board or the stickers) when camd is not."""
    m = live.session.machine
    why = zeros_refusal(m.zeros_unverified, m.zeros_injected)
    if why is None:
        return None
    if proven(m):
        return None  # (the turns are proven: drive_gate applies the allow-list to every call, and the install the speed cap)
    if (
        m.zeros_unverified is None
    ):  # an injected doubt: its refusal names calrun.zeros.clear, the only lift; no check lifts it
        return why
    kick(live)
    if live.vision is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; the hub takes a camera still itself (the plate IMU can only confirm a doubt, never lift it; nothing moves). To check alone while off or stopped, run `cal vision-check`"


@runtime_checkable
class _ReadsCheckedMachine(Protocol):
    """The Python machine: its link's position reads can be too old to drive (the rtcore runner's daemon reads its own)."""

    @property
    def link(self) -> object | None: ...

    def motion_read_refusal(self) -> str | None: ...


def _read_refusal(m) -> str | None:
    """The Python machine's link reads that are too old to drive (its link's own check); the rtcore machine has no such check."""
    # structural on purpose: the check belongs to the link, so any machine whose link carries it is asked
    if isinstance(m, _ReadsCheckedMachine) and m.link is not None:
        return m.motion_read_refusal()
    return None


def proven(m) -> bool:
    """The turns-proven state stands: a camera still proved the whole turns at rest, and no injected doubt is on (host/rules/zeros.py). Only
    a machine that carries the state and admits Enable under it takes it (TurnsProvenHolder: the rtcore machine); the Python machine keeps
    the old rule."""
    return m.zeros_injected is None and isinstance(m, TurnsProvenHolder) and m.admits_turns_proven and m.turns_proven


def proven_allows(m, action: str) -> str | None:
    """Under the turns-proven state, the refusal for `action`, or None: the allow-list, asked by every driving call. A running stream's next target
    and a script's resume pass no install, so the allow-list cannot live only there (review #1030). A motion the state does not allow ends the
    state, refused or not."""
    if not proven(m) or proven_permits(action):
        return None
    end_turns_proven(m)
    return proven_refusal(action)


def proven_install(m, action: str, rate_deg_s: float | None) -> str | None:
    """Under the turns-proven state, the install's refusal for `action`, or None (the other install checks decide): the allow-list, then a move
    home's speed cap. The cap needs the plan's rate, known only at the install (host/rules/zeros.py home_cap_deg_s)."""
    if (why := proven_allows(m, action)) is not None:
        return why
    if action == "move_home" and proven(m):
        return home_refusal(rate_deg_s, home_cap_deg_s())
    return None


RATE_SAMPLES = 2000  # per move of a plan: the crank path's time grid for `planned_rate_deg_s`


def planned_rate_deg_s(plan, rig: dict) -> float | None:
    """An upper bound on the crank speed any leg is asked for along the plan, deg/s. A plan's poses are mm and deg on the platform, so the crank
    speed is the IK's along the path, not the pose's (#1442): each move's crank path through the rig's IK (host/safety/accel.py crank_path, as the
    admission's), on RATE_SAMPLES steps of h = T / RATE_SAMPLES. None when a pose leaves the cranks' reach: an unknown rate, which the cap refuses
    (host/rules/zeros.py home_refusal); so is a move with no finite time to run on, a 0 s move that goes somewhere (a jump), or a bound that is not finite.

    Why it bounds the speed between samples too (#1361), for a leg's angle q(t) on a step [t_k, t_k + h]: by the mean value theorem q' equals the
    step's slope (q_k+1 - q_k) / h at some point of the step, so at any t in it |q'(t)| <= |slope| + h * max |q''| over the step. A second
    difference (q_k+1 - 2 q_k + q_k-1) / h^2 is q'' at some point of its two steps, so the bound takes the largest of them over the whole move,
    per leg, as max |q''|. The assumption: |q''| along the move is no larger than its largest sampled value, i.e. q'' varies little within 2h
    (bounded third derivative). It holds because q is the IK of a min-jerk pose path (a polynomial in t), smooth wherever every leg closes, and a
    plan's path stays where they close (plan_move refuses a path that leaves the workspace). It is weakest in the steep band at the reach edge,
    where the IK's gain grows: checked there against a ground truth 10 times denser (tests/test_home_rate_bound.py)."""
    from kin.crank import CrankIK  # lazy: defers numba
    from host.rules.plan import Path  # lazy: defers mujoco (host/rules/plan.py imports the dynamics model)

    moves = plan.plans if isinstance(plan, Path) else [plan]  # (a Path is moves one after another, at rest at each)
    ik, peak = CrankIK(rig), 0.0
    for move in moves:
        T = float(move.T)
        if not (math.isfinite(T) and T >= 0):  # (NaN, inf, negative: no time the move can be run on)
            return None
        # the planner's null move (planning.py NULL_MOVE) is no motion; any other 0 s move is a jump, at no finite rate
        if T == 0:
            if np.abs(np.asarray(move.end, float) - np.asarray(move.start, float)).max() < NULL_MOVE:
                continue
            return None
        if not (h := T / RATE_SAMPLES) > 0:  # (a time so short its step underflows to 0: no finite rate)
            return None
        try:
            deg = crank_path(ik, [move(k * h) for k in range(RATE_SAMPLES + 1)], 1 / h)
        except ValueError:
            return None
        # (a step too short overflows or reads 0/0: the bound is judged below)
        with np.errstate(over="ignore", invalid="ignore"):
            slope = np.diff(deg, axis=0) / h
            q2 = np.abs(np.diff(slope, axis=0)).max(axis=0) / h  # per leg: the largest second difference, deg/s^2
            bound = float((np.abs(slope).max(axis=0) + h * q2).max())
        # (max() keeps the old peak past a NaN: an unknown rate must not read as a known one)
        if not math.isfinite(bound):
            return None
        peak = max(peak, bound)
    return peak


class MotionHeld(ValueError):
    """A move refused by an Enable hold that stands (`hold_refusal`). The eval trials catch it as their refusal (evals/scenarios.py run)."""


def hold_refusal(m) -> str | None:
    """Why a move is refused by the Enable hold that stands on machine `m` (a turn doubt is motion-only, #1559: it refuses motion, never Enable), or
    None. The one rule drive_gate and the simulated trials apply before any motion."""
    if (held := m.hold_enable) is not None:
        return f"{held}; {HELD_HINTS[held_code(held)]}"
    return None


def drive_gate(live, installing: bool = False, action: str = "move", rate_deg_s: float | None = None) -> str | None:
    """Why a verb that moves the plate is refused now, or None: an Enable hold stands (a whole turn or a calibration write in doubt: the power rules
    refuse Enable for it in the same words, and a plate already on must not move either), a stall, `gate`, or a state not freshly checked (host/calrun/consistency.py). Every
    driving verb asks here (SC9, #1110), and the two install points ask again (`installing`, #1163) for what arose while the way was certified or the
    mode built: under the runner's lock, so from memory alone, nothing read or asked for. `action` is the motion the call is (move_home or
    move; a driving call that is not a move home says move). Under the turns-proven state every call allows only the allow-list, and a motion
    outside it ends the state, refused or not; the install adds a move home's speed cap."""
    m = live.session.machine
    proven_why = proven_install(m, action, rate_deg_s) if installing else proven_allows(m, action)
    if proven_why is not None:
        return proven_why
    if (why := hold_refusal(m)) is not None:
        return why
    if (why := _read_refusal(m)) is not None:  # the Python machine's only (the rtcore machine has no such read check)
        return why
    if installing:
        zeros = None if proven(m) else zeros_refusal(m.zeros_unverified, m.zeros_injected)
        return stalled(live) or zeros or live.consistency.refusal(live, installing=True)
    return stalled(live) or gate(live) or live.consistency.refusal(live)  # (the zeros gate motion, never Enable)


def stalled(live) -> str | None:
    """Why the host is in no state to drive the real machine: it stalled past the G474's silence limit in the last STALL_HOLD_S (the stall watch's
    record, host/base/stallwatch.py). An emulated machine's stall is the test computer's load: nothing moves."""
    return None if (got := _stall(live)) is None else _stall_why(*got)


def hold_off(live) -> dict | None:
    """What `stalled` refuses for, as /api/deploy serves it (`hold_off`): the seconds until a driving verb is no longer refused for a stall, and
    why; None while it is not. jobdesk keeps the bench's holder from starting meanwhile (jobdesk#104: a REAL job that started inside the window
    was refused at its first motion, `move home`)."""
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
