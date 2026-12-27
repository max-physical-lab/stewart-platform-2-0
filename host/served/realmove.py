"""Go on the served machine (host/served/reallive.py): {type: move, target, speed}, the minimum-jerk move of host/rules/plan.py.

The certified way from the setpoint to `target` in the motion space (a rest
outside it is left by its way out: host/safety/guard.py move), planned at `speed` (0 < speed <= 1: the share of the fastest move the drives allow,
host/rules/plan.py: T = Tmin / speed) — or, with no speed on a move home or a park, the fixed way (host/session/homeplan.py: the plate's
limits, as every fixed way) — and run as the host's mode `Go` from the tick that installs it. Certified and planned in the certify worker's
process (host/safety/certify.py: on this process's GIL the tick would be made late by seconds), under what host/served/realscripts.py asks of a start: the
machine on and its pose known, nothing already running, the lease the page's. The move ends in a Hold at its target the moment its time
is up (`RealLive.watchdog`), or when its page is gone, a Stop comes, or the machine leaves `on`. While it is certified and planned the frames
say where that is (`certifying`: {move, mode, stage, percent}, as the simulated way out's): ~0.1 s on felix, seconds for a way out or a
worker still building."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from host.base import tracking
from host.base.linkvocab import LinkError
from host.base.poseio import as_pose
from host.base.refused import Refused, refused_for
from host.base.rigdata import MOVE_SPEED, PLATFORM
from host.cal import zerogate
from host.link.reads import READ_FRESH
from host.rules import zeros
from host.session import leasing
from host.session.scriptrun import ScriptRun

from ..safety import certify
from . import jobs
from .realscripts import ask

SETTLE_S = 2.0  # s after the move's time for the encoders to say it is there (chosen; a park's wait for the park pose is the same, realpark.settle)


class Go:
    """Host mode: `plan` (host/rules/plan.py Plan or Path) from its first tick (t0), then the watchdog holds where it ends.

    The clock starts at the first tick that runs it, not when the Go is made: between the two the certification's handover waits for the
    tick's lock, and on a loaded host that took ~20 ms (12-01, felix under the lanes' load): a 0.1 s approach move then began 8 % along
    its path, a 0.16 deg step in one tick, and the runtime guard (host/safety/accel.py) stopped the host."""

    frame = None  # (takes no camera frames: Host.frame reads it on every frame, #345)
    label = "move"  # the session mode it is (host/contract/modereg.py)
    job: str | None = (
        None  # its id in the job journal (host/served/jobs.py; None: not journaled, a dry move's or a test's)
    )

    def __init__(self, plan, t0: float | None = None, park: bool = False):
        self.plan, self.t0 = plan, t0
        self.park = park  # its end releases the drives (host/served/realpark.py)
        self.parked: np.ndarray | None = None  # the measured pose a park was released at; None: not released by it
        self.recovery_epoch: int | None = None
        self.recovery_check: Callable[[], str | None] | None = None
        self.recovery_deadline: Callable[[], float | None] | None = None
        self.dropped: str | None = (
            None  # why the daemon did not carry it out (host/served/realhold.py daemon_dropped, #1525; realstart.py): its verdict is `dropped`
        )
        self.cut: str | None = None  # what ended it before its time was up (host/session/basicmodes.py cut)

    def pose(self, t: float, host) -> np.ndarray:
        if self.t0 is None:
            self.t0 = t
        return self.plan(min(max(t - self.t0, 0.0), self.plan.T))

    def over(self, t: float) -> bool:
        return self.t0 is not None and t - self.t0 >= self.plan.T

    def state(self, t: float) -> dict:
        """The frame's `move` (progress 0..1, its length T s, `to`: the pose it ends at)."""
        done = 0.0 if self.t0 is None else (t - self.t0) / self.plan.T if self.plan.T > 0 else 1.0
        return {"progress": min(1.0, max(0.0, done)), "T": self.plan.T, "to": [float(x) for x in self.plan.end]}


def ended(s, go: Go) -> dict:
    """How the move `go` ended, the frames' `moved` (#1117): `dropped` when the daemon abandoned or refused it (`why`: its reason, #1525, and the machine's fault); `done` is the
    plate within the tolerance (host/base/tracking.py) on reads no older than the firmware's own limit, and for a park its release (`Go.parked`: the plate
    may sink once the drives are off); else `short`, or `stale` (where the plate is is not known). `t`: the run clock's, as the frames'. Under the
    runner's lock."""
    if go.dropped is not None:  # not carried out by the daemon: where the plate stopped is not the move's doing (#1525)
        st = s.machine.status()  # (a daemon that refuses a motion of a faulted machine does not say the fault)
        fault = f"; the machine is in fault: {st.fault or 'no reason given'}" if st.state == "fault" else ""
        return {"outcome": "dropped", "why": f"{go.dropped}{fault}", "t": round(s.runner.clock.now(), 6)}
    h = s.host
    age = float(np.max(h.sync.local(s.runner.clock.now()) - h.enc.t)) if h.enc is not None else math.inf
    if go.parked is not None:
        outcome = "done"
    elif not age <= READ_FRESH:  # (NaN: a leg never read)
        outcome = "stale"
    else:
        there = not go.park and tracking.arrived(*tracking.residual(h.measured(), go.plan(go.plan.T)))
        outcome = "done" if there else "short"
    return {"outcome": outcome, "t": round(s.runner.clock.now(), 6)}


def settle(live, session, go: Go, why: str | None = None) -> None:
    """One pass on a move's Go that has run its length (the watchdog's, host/served/realhold.py): hold once the plate is measured within the
    tolerance of the move's end, else look again at the next pass until SETTLE_S after the move's time, then hold and let `ended` say how it
    stopped. The plan ends at rest at its end, but the plate follows it late: the machine's own tracking (the daemon's pose filter and the
    link) was 0.05-0.15 s behind the plan's end on the emulated machine (local hub, 30 moves of 37.5 mm: reach 0.13-0.22 s from the command
    against T 0.08-0.22 s), more than the watchdog's pass (50 ms), so a verdict taken at the pass that saw the plan's time up read `short`
    on a plate that was on its way and arrived 0.1 s later (#1536: ~1 move in 8 on the SIM hub, final 0.004 mm). Under no lock: it takes the
    runner's own for the reads."""
    with session.runner.lock:
        if session.host.mode is not go:  # a Stop (or another mode) came since the watchdog's reading
            return
        pose, t = session.host.measured(), session.host.t
    if not tracking.arrived(*tracking.residual(pose, go.plan(go.plan.T))) and t - go.t0 - go.plan.T <= SETTLE_S:
        return
    live.hold(why, label="idle" if go.recovery_epoch is not None else None, ends=go)


def pin_unfinished(idle, moved: dict | None) -> None:
    """A machine that did not do what it was told (`ended`'s verdict) does not move by itself next (#1117): the idle park is pinned."""
    if moved is not None and moved["outcome"] != "done":
        idle.pin(
            f"the last move ended {moved['outcome']}: it does not park by itself; `park` parks it once nothing holds a move back "
            "(a doubted zero, an Enable hold, a stalled host: it says which), `power enable` takes it again"
        )


def _limit_recovery(plan, speed, plan_at_speed, rig):
    """Fit the recovery plan within the camera's crank-speed bound and verify the new plan. The way is
    the slower of its own timing and the cap: `speed` None (the fixed way) replans at the share its T
    already took (Tmin/T), slowed by the same factor; refusals exactly as at a share's speed."""
    cap, rate = zeros.home_cap_deg_s(), zerogate.planned_rate_deg_s(plan, rig)
    if rate is None or cap is None or not math.isfinite(rate) or not math.isfinite(cap) or cap <= 0:
        raise ValueError("move home refused: recovery crank speed or cap is unavailable")
    if rate > cap:
        # Plan duration is inversely proportional to speed. Leave margin for sampling and rounding.
        share = speed if speed is not None else (plan.Tmin / plan.T if plan.T > 0 else 1.0)
        speed = share * 0.98 * cap / rate
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("move home refused: no finite recovery speed")
        plan = plan_at_speed(speed)
        rate = zerogate.planned_rate_deg_s(plan, rig)
    if why := zeros.home_refusal(rate, cap):
        raise ValueError(why)
    return plan, speed, rate


def _speed(msg: dict) -> float:
    """The share of the fastest move that is asked (host/base/rigdata.py MOVE_SPEED: when none is); ValueError outside (0, 1]."""
    speed = msg.get("speed", MOVE_SPEED[PLATFORM])
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed <= 1:
        raise ValueError(f"speed {speed!r}: want 0 < speed <= 1 (of the fastest move)")
    return speed


def _asked_speed(msg: dict) -> float | None:
    """The operator's explicit share, or None when no speed was given (the fixed way decides)."""
    return _speed(msg) if "speed" in msg else None


def _resolved_speed(asked: float | None, park: bool, going_home: bool) -> float | None:
    """No speed given: a move home or a park takes the fixed way (None, host/session/homeplan.py); any
    other target takes MOVE_SPEED. An explicit share stands."""
    if asked is not None:
        return asked
    return None if park or going_home else MOVE_SPEED[PLATFORM]


def start(live, page, msg: dict, park: bool = False) -> str | None:
    """A move's start, refused (ValueError) before anything changes: a pose and a speed, the machine on, nothing running, the way
    certified. Then it is the host's under `page`'s lease, and the page is told {planned: T, Tmin, binding, dry}; with `dry: true`
    the move is planned and told only. Returns the started move's job (host/served/jobs.py; None: only planned). It is this thread's work (RealLive.work): whatever ends that, a Stop first of all, voids this Go (`drive`).
    No speed given: a move home (or a park) takes the fixed way (host/session/homeplan.py, the plate's limits, as every
    start does); any other target takes MOVE_SPEED. An explicit speed is always the operator's share."""
    speed = _asked_speed(msg)
    target = as_pose(msg.get("target"))
    dry = (
        msg.get("dry") is True
    )  # only planned and said (planned, dry): nothing is driven (the page's "how long would it take")
    s = live.session
    if isinstance(s.host.mode, (Go, ScriptRun)):
        raise ValueError("still moving: Stop it, or wait for it to end")
    work = live.work  # (before the waits below)
    watch = certify.Watch(work, {"kind": "move", "name": "move", "move": target.tolist(), "mode": "move"})
    with certify.certifying(live, watch, gives_way=page is None):
        s.require_on(
            planning=dry, settle=True, still=None if dry else watch
        )  # a dry move plans on a lost pose from the camera's (plan_start); a move that drives needs the pose
        p = s.ready()[0]
        # the allow-list's move home (host/rules/zeros.py): the same as at the install
        going_home = not park and bool(np.allclose(target, p.home))
        speed = _resolved_speed(speed, park, going_home)
        if (
            not dry and (why := zerogate.drive_gate(live, action="move_home" if going_home else "move")) is not None
        ):  # driving on zeros the camera has not checked (host/calrun/zerocheck.py)
            raise refused_for("move", why)
        with s.runner.lock:
            since = s.plan_start()  # what the certification starts from (the setpoint, or the camera's pose while lost): `drive` looks at it again
        walks = watch.worker = certify.planner(p.signature)

        def plan_at_speed(limited_speed):
            return ask(walks, "plan_home", since, target, s.runner.rate, p.rig, limited_speed, watch=watch)

        plan = plan_at_speed(speed)
        recovery = going_home and zeros.trust_of(s.machine) is zeros.ZeroTrust.WHOLE_TURNS
        rate = None
        if recovery:
            plan, speed, rate = _limit_recovery(plan, speed, plan_at_speed, p.rig)
        elif not dry:
            rate = zerogate.planned_rate_deg_s(plan, p.rig)
        go = None
        if not dry:
            go = Go(plan, park=park)
            digest = jobs.params_digest(target=target.tolist(), speed=msg.get("speed"), park=park)
            job = live.jobs.intent(go, leasing.by(live, page), target.tolist(), digest, park)
            _install(live, page, go, job, since, work, action="move_home" if going_home else "move", rate_deg_s=rate)
            s.log.add("move", target=target.tolist(), speed=speed, T=plan.T, job=go.job)
    if page is not None:  # (the idle park's Go answers nobody)
        named = {} if go is None else {"job": go.job}
        live._out(
            {
                "type": "planned",
                "to": page,
                "T": plan.T,
                "Tmin": plan.Tmin,
                "binding": plan.binding,
                "dry": dry,
                **named,
            }
        )
    return None if go is None else go.job


def _install(live, page, go: Go, job: str, since, work: certify.Work, **gate) -> None:
    """`go` started (RealLive.drive). A start that raises has left nothing driving, and its job has ended: `not_sent`, or as its hold ended it when the daemon
    did not play what it was sent (host/served/realstart.py `_not_taken`). JobRefused: the refusal's words and code, as a command's refusal says them
    (host/served/reallive.py run_command)."""
    try:
        live.drive(page, go, None, since, work, **gate)
    except Exception as e:
        why = str(e) if isinstance(e, (ValueError, LinkError)) else f"{type(e).__name__}: {e}"
        live.jobs.refused(go, why)
        raise jobs.JobRefused(why, job, code=e.code if isinstance(e, Refused) else None) from e
