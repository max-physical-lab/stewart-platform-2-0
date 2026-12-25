"""The zeros gate, for MOTION only (#1559): a move, a stream, a script or a park is refused while the machine's zeros are doubted, by a real doubt
(`zeros_unverified`) or an injected one (`zeros_injected`; host/machine/machine.py zeros_refusal). Enable is never gated by the zeros: an enabled
machine holds where its cranks are, read off the encoders. Every driving verb reaches this through `drive_gate` (the one admission point for motion).
The camera is the authority for the zeros: a trusted still near home writes every leg's fraction from the camera and trusts them in the same commit,
a still away from home writes whole turns only and proves them (host/calrun/zerocheck.py, host/calrun/rezero.py); no encoder agreement gates either
write (#1690). Only a real doubt is lifted by a still: an injected one by calrun.zeros.clear alone. The check is asked for from the vision thread —
from this gate itself on a refusal path only (`kick`, backed off: the motion was already refused, so nothing new can move while the check runs, and
the check never stops a held machine — it refuses while `on`) — and the still's pose decides whether it trusts
or only proves; with no camera still the plate IMU can refuse a zero but never trust one (camd down, the dark)."""

from __future__ import annotations

import math
import time
import weakref

import numpy as np

from host.base.fwcfg import const
from host.base.refused import HOST_STALLED, Reason
from host.machine.machine import zeros_refusal
from host.rules.planning import NULL_MOVE
from host.rules.zeros import (
    RECOVERY_EVIDENCE_MAX_S,
    ZeroTrust,
    end_turns_proven,
    home_cap_deg_s,
    home_refusal,
    proven_permits,
    proven_refusal,
    recovering,
    trust_of,
    turns_epoch,
)
from host.safety.accel import crank_path
from host.safety.powerrules import HELD_HINTS, held_code

HOST_QUIET_S = const("USB_QUIET")  # s: a host silent this long is one the G474 holds against
STALL_HOLD_S = 60.0  # s after such a stall of the host before it may start a motion again (38 REAL sessions: they come in bursts, under load)
KICK_BACKOFF_S = 10.0  # s between the gate's automatic check asks (#1671): a refused drive re-asks no sooner, so repeated refusals do not ORIGIN in a loop
_kicked_at: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # the hub -> the monotonic time of its last accepted automatic check ask (weak: a dead hub's entry goes with it)


def check_blocker(session) -> str | None:
    """Why an automatic zeros check must not start on `session` (None when it will run): the machine is not off or stopped, or a recovery
    move_home is installed (the host's mode bound to the turns proof, `zeros.recovering`). Any other installed move runs only while `on`,
    which the state check already refuses. Checked before any turns proof is ended for a check (#1690 round 3): ending it behind a move the
    proof admitted would void that move's epoch and hold the machine mid-move, so a check that will not run ends nothing and asks for no still."""
    if (state := session.machine.status().state) not in ("off", "stopped"):
        return f"the machine is {state}"
    host = session.host
    if host is not None and recovering(host.mode):
        return "a recovery move is installed"
    return None


def gate(live, action: str = "move", *, installing: bool = False, rate_deg_s: float | None = None) -> str | None:
    """Decide which motion the current encoder calibration evidence permits."""
    m = live.session.machine
    trust = trust_of(m)
    if trust is ZeroTrust.HOME_VERIFIED:
        return None
    if trust is ZeroTrust.WHOLE_TURNS:
        if not proven_permits(action):
            if check_blocker(live.session) is None:
                # (at rest with nothing installed a check asked now will run; only then does it end the proof it replaces)
                end_turns_proven(m)
                if not installing:
                    kick(
                        live
                    )  # (the fraction is pending: a still near home completes the trust, #1690; backed off like every automatic ask)
            return proven_refusal(action)
        if installing and action == "move_home":
            return home_refusal(rate_deg_s, home_cap_deg_s())
        return None
    why = zeros_refusal(m.zeros_unverified, m.zeros_injected)
    if installing or m.zeros_injected is not None:
        return why
    kick(live)
    if live.vision is None:
        return f"{why}; camd is not running (no camera): start it, the hub then takes the check still itself"
    return f"{why}; run `power stop` if still on, then `cal vision-apply` here while nothing moves"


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
    from host.rules.plan import Path  # lazy: defers mujoco (host/rules/plan.py imports the dynamics model)
    from kin.crank import CrankIK  # lazy: defers numba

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


def drive_gate(
    live, installing: bool = False, action: str = "move", rate_deg_s: float | None = None, again: bool = False
) -> str | None:
    """Check calibration trust and machine holds before planning and again before installing motion.

    Nor does a motion start on zeros the daemon has not confirmed (host/served/orders.py `cal_late`).
    Recovery Home is authorized by live camera evidence at the runner. Ordinary motion uses the rest consistency check.
    The install check runs under the runner lock and reads only in-memory state. `again`: the second one of a start, once what ran is held for it
    (host/served/realstart.py): from motion or from rest, and on how old a look, was asked at the first.
    """
    m = live.session.machine
    refuse = gate(live, action, installing=installing, rate_deg_s=rate_deg_s)
    if reason := hold_refusal(m) or stalled(live) or live.session.runner.orders.cal_late or refuse:
        return reason
    if trust_of(m) is ZeroTrust.WHOLE_TURNS or again:
        return None
    return live.consistency.refusal(live, installing)


def arm_home_recovery(live, session, mode, action: str) -> None:
    """Bind a recovery move to the exact current calibration and camera observation epochs."""
    machine = session.machine
    if action != "move_home":
        return
    trust = trust_of(machine)
    if trust is ZeroTrust.HOME_VERIFIED:
        return
    if trust is ZeroTrust.UNCONFIRMED:
        raise ValueError("move home refused: the camera's whole-turn proof ended")
    vision = live.vision
    if vision is None:
        raise ValueError("move home refused: the camera is unavailable")
    epoch = turns_epoch(machine)
    camera_epoch = vision.recovery_epoch()

    def check() -> str | None:
        if live.session is not session:
            return "the camera's whole-turn proof ended"
        if why := vision.recovery_evidence(camera_epoch, RECOVERY_EVIDENCE_MAX_S):
            return why
        if trust_of(machine) is not ZeroTrust.WHOLE_TURNS or turns_epoch(machine) != epoch:
            return "the camera's whole-turn proof ended"
        return None

    def deadline() -> float | None:
        if check() is not None:
            return None
        return vision.recovery_deadline(camera_epoch, RECOVERY_EVIDENCE_MAX_S)

    if (why := check()) is not None:
        raise ValueError(f"move home refused: {why}")
    mode.recovery_epoch = epoch
    mode.recovery_check = check
    mode.recovery_deadline = deadline


def stalled(live) -> str | None:
    """Why motion is refused after a stall at or above the G474's silence limit within STALL_HOLD_S, as reported by daemon telemetry.
    Returns None for an emulated machine or when there is no qualifying recent stall."""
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


def _stall_why(ms: float, ago: float, who: str) -> Reason:
    at = time.strftime("%H:%M:%S", time.localtime(time.time() - ago))
    return Reason(
        f"the host stalled {ms:.0f} ms ({who}) at {at}, {ago:.0f} s ago: the G474 holds past {HOST_QUIET_S * 1e3:.0f} ms of host silence, "
        f"so nothing is started until {STALL_HOLD_S - ago:.0f} s from now (computer load: `jobdesk board`)",
        HOST_STALLED,
    )


def kick(live) -> None:
    """Ask the vision thread for the check while the zeros are doubted, at most once per KICK_BACKOFF_S: only an accepted ask starts the
    clock, so a busy thread (its ask refused) is re-asked at the next gate, and repeated refusals while no still can verify do not ORIGIN
    in a loop. An explicit ask (calrun.vision.check) is never backed off: it does not go through here. The gate calls this only where it has
    just refused the motion and a check will run (off or stopped, no move installed: `check_blocker`): the check's still and write run while
    that refusal stands, the check ends any older proof before its still, and it refuses while the machine is `on` — never settling it — so no
    ask here can stop, brake or outrun a move the gate permitted. A permitted move home is never kicked for: its install must find the proof it
    was admitted under intact."""
    vc = live.vision
    if vc is None or live.session.machine.zeros_unverified is None:
        return
    now = time.monotonic()
    if now - _kicked_at.get(live, -math.inf) < KICK_BACKOFF_S:
        return
    try:
        vc.check_zeros(live.admitted_epoch())  # (a Stop after the ask voids its write)
    except ValueError:  # (busy: the next gate or the next job asks again)
        return
    _kicked_at[live] = now
