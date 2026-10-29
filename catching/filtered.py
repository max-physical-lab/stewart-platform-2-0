"""The live host's Catch (catching/steer.py SteerCatch) behind the shield and the drives' feasibility filter, nothing learned.

Every host tick the planner (SteerCatch, unchanged) gives its pose p(t); `want` (here p) is projected by the runtime shield
(catching/shield.py) and then moved toward no faster than the drives follow (catching/slew.py `guarded`: the one kernel the env, the residual
mode and this share). The planner runs on a shadow Host (books only) that keeps its own poses: it reads frames through the plate it
commanded and learns the hidden level from that account, as the env's planner does (rl/catchres.py: reading the shield's clips back
lost 6 points as level error), while the real host keeps what was sent. `stats["rl_tick_s"]` is this wrapper's own wall time per
tick, `poses` the sent tilted poses (catching/posecheck.py's sampling), `stats["rl_clip_ticks"]` the ticks the shield moved the
setpoint, `stats["rl_slew_ticks"]` those the filter did (the sent pose differs from the shield's by > 1e-9).
Subclasses override `want` (the target before the shield) and `sent` (after the tick).
"""

from __future__ import annotations

import math
import time
from collections import deque

import numpy as np

from host.machine import RPM_MAX

from .machine import ASSETS
from .offtick import KEEP
from .shield import Shield
from .shieldkern import work as shield_work
from .slew import frozen as slew_frozen, guarded, work as slew_work
from .steer import SteerCatch
from .tiltcap import lean1

TILT_KEEP, EVERY = 0.5, 4  # deg, ticks: the sent poses kept for the collision replay (catching/posecheck.py's defaults)
DT = 1.0 / 800.0  # s: the host's tick
DT_MIN, DT_MAX = 1e-5, 0.01  # s: the tick interval the filter takes as it stands (a stalled host's long one moves the setpoint its speed's share)


def violates(pose: np.ndarray, shield: Shield) -> bool:
    """A sent pose the shield would move again, or whose tilt is past the table's least-of-brackets cap."""
    from .shieldkern import cap_at, lean

    out, _ = shield.project1(pose)
    th, phi = lean(pose[3], pose[4])
    return bool(np.abs(out - pose).max() > 1e-6 or th > cap_at(pose[0], pose[1], pose[2], phi, *shield.env.args()) + 1e-6)


_SHIELDS: dict[tuple, Shield] = {}


def shield_for(wait) -> Shield:
    """This process's shield for the wait pose `wait`, built once. The planner's worker has none of the tick thread's own (catching/offtick.py
    OFF_KEEP: not sent with every call) and its pull-in reads the shield's cap (`FilteredCatch._pull_cap`); the tick thread's keeps its own."""
    from .machine import _BUILT, assets, fresh

    fresh()  # (a rebuild since: the assets anew, and a new stamp keys a new shield: its envelope, limits and IK are the build's)
    assets()
    key = (_BUILT[0], tuple(float(x) for x in wait))
    if (s := _SHIELDS.get(key)) is None:
        if len(_SHIELDS) >= 8:  # (a study sweeping z_wait: bounded)
            _SHIELDS.clear()
        s = _SHIELDS[key] = Shield(np.asarray(wait, float))
    return s


def warm_kernels(shield: Shield, slew: tuple[float, float]) -> None:
    """`Shield.project1`, `cap_any` and `guarded` once, on copies of a pose near the shield's safe pose (the live host's build warms them the same way:
    host/report.py warm; the numba signature is the same for any shield)."""
    pose = shield.base.copy()
    shield.project1(pose)
    shield.cap_any(pose[None])  # (the pull-in's cap, `FilteredCatch._pull_cap`: on the tick thread when the planner is `tick`)
    args, x, v, o7 = shield.args(), shield.base.copy(), np.zeros(6), np.empty(7)
    tgt = pose + [0.5, 0.0, 0.5, 0.0, 0.5, 0.0]
    guarded(tgt, x, v, DT, slew[0], slew[1], *args, shield_work(), slew_work(), o7)  # pyright: ignore[reportCallIssue]  # numba dispatcher


class FilteredCatch(SteerCatch):
    AUDIT = False
    OFF_KEEP = KEEP | {"shield", "slew", "sws", "lx", "lv", "t_last", "_g", "shadow", "poses", "kept", "wait"}  # (catching/offtick.py: the tick
    # thread's own, not sent to the planner worker with every call)

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        import json

        from host.host import Host

        self.wait = self.base.copy()
        self.wait[2] = self.spec.z_wait
        self.shield = Shield(self.wait)
        self.slew, self.sws = slew_frozen(RPM_MAX), slew_work()
        self.lx, self.lv = self.wait.copy(), np.zeros(6)
        self.t_last: float | None = None
        self._g = (self.shield.args(), shield_work(), np.empty(7))
        self.shadow = Host(json.loads((ASSETS / "rig.json").read_text()))
        self.shadow.setpoint = None  # pyright: ignore[reportAttributeAccessIssue]  # Host's first tick reads None as "none yet"
        self.poses: list = []
        self.kept = 0
        self.stats["rl_tick_s"] = deque(maxlen=20000)
        self.stats["rl_clip_ticks"] = self.stats["rl_slew_ticks"] = self.stats["rl_shield_viol"] = 0
        self.stats["rl_cut"] = [0, 0, 0.0]  # [ticks the planner asked > TILT_KEEP, of them ticks the shield cut the tilt by > 0.05°, the deg it cut]

    def warm_tick(self) -> None:
        """The tick's two kernels, `Shield.project1` and `slew.guarded`, run once on copies (catching/tickwarm.py): they load from numba's
        cache at their first call, ~120 ms on the first pose() (the host's budget 1.25 ms; later calls 0.14-0.3 ms). The mode's own state
        (the filter's x, v, the shield's scratch) is not touched."""
        warm_kernels(self.shield, self.slew)

    def _shield(self) -> Shield:
        """This mode's shield; the planner's worker has none of the tick thread's own: its build for the wait pose (`shield_for`)."""
        shield = self.__dict__.get("shield")
        if shield is None:
            wait = self.base.copy()
            wait[2] = self.spec.z_wait
            shield = shield_for(wait)
        return shield

    def _pull_cap(self):
        return self._shield().cap_any if self.spec.pull_shield else None

    def _depth_cap(self):
        """The heave's depth reads the shield's cap whether or not the pull-in does (g overstates it by up to 4.5°)."""
        return self._shield().cap_any

    def _shadow(self, host):
        sh = self.shadow
        if sh.setpoint is None:
            sh.setpoint = np.asarray(host.setpoint, float).copy()
        sh.t = host.t
        return sh

    def frame(self, f, host) -> None:
        super().frame(f, self._shadow(host))

    def want(self, p: np.ndarray, t: float, host) -> np.ndarray:
        return p

    def sent(self, p: np.ndarray, out: np.ndarray) -> None:
        """After the tick: the planner's pose and what was sent."""

    def pose(self, t: float, host) -> np.ndarray:
        sh = self._shadow(host)
        p = np.asarray(super().pose(t, sh), float)
        sh.setpoint = p.copy()
        sh._keep(t)
        t0 = time.perf_counter()
        want = self.want(p, t, host)
        tgt, clip = self.shield.project1(want)
        self.stats["rl_clip_ticks"] += int(clip > 0)
        if (th := lean1(want)) > TILT_KEEP:  # (what the plan asked of the tilt against what the shield let through)
            cut = th - lean1(tgt)
            self.stats["rl_cut"][0] += 1
            self.stats["rl_cut"][1] += cut > 0.05
            self.stats["rl_cut"][2] += max(cut, 0.0)
        args, ws, o7 = self._g
        if self.t_last is None:  # the filter starts where the plate is (the live host's approach to the wait pose is planned from there)
            self.lx, self.lv = np.asarray(host.setpoint, float).copy(), np.zeros(6)
        dt = DT if self.t_last is None else min(max(t - self.t_last, DT_MIN), DT_MAX)  # the interval as it was: a late tick then its catch-up
        self.t_last = t  # 0.1 ms behind it would, at a fixed step, read as 8× the speed (trial.py limits: rpm per tick pair)
        guarded(tgt, self.lx, self.lv, dt, self.slew[0], self.slew[1], *args, ws, self.sws, o7)  # pyright: ignore[reportCallIssue]  # numba dispatcher
        out = o7[:6].copy()
        self.stats["rl_slew_ticks"] += int(np.abs(out - tgt).max() > 1e-9)
        self.sent(p, out)
        if math.degrees(math.acos(min(1.0, math.cos(math.radians(out[3])) * math.cos(math.radians(out[4]))))) > TILT_KEEP:
            self.kept += 1
            if self.kept % EVERY == 0:
                self.poses.append(("catch" if self.handed is None else "glide", [float(x) for x in out]))
        self.stats["rl_tick_s"].append(time.perf_counter() - t0)
        if self.AUDIT:
            self.stats["rl_shield_viol"] += violates(out, self.shield)
        return out


class AuditedCatch(FilteredCatch):
    """Every sent pose checked against the shield and the table (stats["rl_shield_viol"], outside the timed part)."""

    AUDIT = True


def filtered_catch(audit: bool = False) -> type:
    """The class catching/trial.py's setup builds the mode from (module level: catching/offtick.py sends it to the planner's worker by name)."""
    return AuditedCatch if audit else FilteredCatch
