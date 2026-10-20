"""Catch: the host catches a ball coming down onto the plate, then balances it.

The plate waits level at `z_wait` (pose z; the base pose's x, y and yaw: home)
with room below for touches and docks. Frames feed the flight estimator
(host/flight.py), the plate's top surface being the host's own plan (the
platform follows its setpoint, which leads the plan by `lag`). Once a flight
is known well enough (`n_min` frames since its last bounce, σ_vz ≤
`sigma_vz`) it is planned (catching/plan.py: dock > touch > hold, the
oracle's rules and limits) from the plan as it will stand when the new one
takes over: `plan_delay` s after the frame arrived (the planner's budget;
each replan's wall time is kept in `stats` against it), the old plan cut
there + lag. Later frames of the same flight replan it while its next contact
is more than `commit` s away (a better estimate, a better dock).

Hand-off: once the estimate says the ball is on the plate or only hopping
(its height above the plate plus (v − v_plate)²/2g below HAND_HOP, as of the
last frame) and the plan is at rest, for `seat_s` s,
the Balance mode (host/modes.py) takes over at once, its filter seeded with
the ball's position and velocity on the plate: it balances about a base that
glides from the plate's height to its own (home) on a heave quintic at
≤ `glide` mm/s, its tilt capped at `glide_tilt` far below home, its own cap
within GLIDE_NEAR, linear over GLIDE_RAMP between (a blind approach, Balance's own, let a ball that landed rolling
reach the edge: 0.65 s for 33 mm).

Again: once the ball is gone (no sighting for the flight's `lost` s with the
plan at rest, or Balance forgot it and levelled the plate), the plate rises
back to the wait pose (`rise` s) for the next one. A new ball in flight while
Balance holds the last one (seen INCOMING_MM above the plate on INCOMING_N frames
in a row: higher than any hop a balanced ball makes) re-arms at once, the pose
blended from Balance's over BLEND s: Balance does not read airborne balls, so it
would keep the plate until it forgot the old one, and the new one's first contact
would land on a plate that does not cushion it.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, replace
import numpy as np

from balance.ball import Ball
from balance.camera import Camera
from catching.machine import fresh, wait_z, z_range
from catching.oracle import SETTLED_HOP, STILL
from catching.plan import flight, path_until, replan
from catching.stroke import LAG
from catching.traj import Path

from .extfeed import CatchTold
from .flight import Flight, FlightSpec, PlanSurface
from .modes import Balance


HISTORY = 100  # catches whose plan is kept
STATS = 20000  # wall times kept (a live session runs for hours): 25 s of ticks
HAND_HOP = 10.0  # mm: a hop lower than this is Balance's: too short (~90 ms) to plan in time
# (n_min frames 25 ms + latency ≤ 40 + plan_delay 10 + commit 20); a ping-pong ball left hopping 1–8 mm
# for 0.5 s with nothing in control rolled off at 170 mm/s (gates)
GLIDE_NEAR = 5.0  # mm below home from where Balance has its full tilt back
GLIDE_RAMP = 20.0  # mm over which it gets it back
INCOMING_MM, INCOMING_N = 50.0, 2  # a sighting this high above the plate, this many frames in a row, while
# Balance holds a ball: a new flight (a hop off a balanced ball stays under HAND_HOP)
BLEND = 0.1  # s from Balance's last pose to Catch's at such a re-arm


@dataclass(frozen=True)
class CatchSpec:
    z_wait: float | None = None  # pose z (mm) the plate waits at (None: catching/machine.py wait_z)
    rise: float = 0.5  # s from the pose it starts at to the wait pose
    n_min: int = 3  # frames of a flight before it is planned
    sigma_vz: float = 80.0  # mm/s
    commit: float = 0.02  # s: no replan once the next planned contact is closer (meet's shortest segment)
    n_refine: int = 2  # frames of a flight before it refines a dock predicted for it (a touch's)
    plan_delay: float = 0.01  # s from a frame's arrival to its plan in force
    seat_s: float = 0.05  # s on a plate at rest before the hand-off
    lag: float = LAG  # s: setpoint ahead of the plan (catching/stroke.py)
    glide: float = 150.0  # mm/s (peak) of the base's way home after the hand-off
    glide_tilt: float = 3.0  # deg: Balance's tilt (and its pivot's translation) on the way, while
    # more than GLIDE_NEAR below home: its cap is certified at home only; tilting 12° at z −7 drove the
    # drives 128° (motor) off their reference near the R1 floor


class Catch(CatchTold):
    def __init__(self, ball: Ball, cam: Camera, balance: Balance, spec: CatchSpec = CatchSpec(),
                 flight_spec: FlightSpec = FlightSpec(), approach=None):
        """`approach` (plan, t0): a planned move to the base first (host/plan.py; the live
        session's certified way home), from host time t0; the wait starts where it ends."""
        fresh()  # the planner's tables of the assets as they are now (catching/machine.py)
        spec = replace(spec, z_wait=wait_z()) if spec.z_wait is None else spec
        self.ball, self.cam, self.balance, self.spec, self.approach = ball, cam, balance, spec, approach
        lo, hi = z_range()
        if not lo <= spec.z_wait <= hi:
            raise ValueError(f"Catch waits at z {spec.z_wait}: outside the plans' range [{lo:.2f}, {hi:.2f}] mm "
                             f"(motion_space.json home.heave)")
        self.base = np.asarray(balance.base, float)
        self.z_off = cam.center[2] + cam.plate_top  # world z of the plate top at pose z 0, level
        self.r = ball.radius * 1e3
        self.flight = Flight(cam, ball, PlanSurface(self, Catch._surface), flight_spec)
        self.path: Path | None = None
        self.pending: tuple | None = None  # (t in force, path, events)
        self.events: list = []  # every planned event in force (a replan of a flight replaces its own)
        self.done = 0  # events of flights already past
        self.phase = None  # the flight (estimator's bounce count) the plan in force is for
        self.seated: float | None = None  # since when the ball has sat (or hopped low) on a plate at rest
        self.low = False  # as of the last frame: on the plate or hopping below HAND_HOP
        self.handed: float | None = None  # host time of the hand-off
        self.glide: Path | None = None  # the base's heave from there to home
        self.hand_offs: list[float] = []  # host times of every hand-off so far
        self.past: deque = deque(maxlen=HISTORY)  # (path, events) of every catch before a re-arm
        self.seen = None  # the last frame that reached it (the pages' camera panel)
        self.incoming = 0  # frames in a row, while balancing, that saw a ball INCOMING_MM up
        self.blend: tuple | None = None  # (t, pose) a re-arm blends from
        self.stats = {"tick_s": deque(maxlen=STATS), "plan_s": deque(maxlen=STATS), "plans": 0, "failed": 0,
                      "jumps": 0}

    def _surface(self, t: float) -> tuple[float, float]:
        if self.path is None:
            return -np.inf, 0.0
        return self.z_off + self.path.at(t), self.path.at(t, 1)

    def _glide_cap(self, base) -> float:
        """deg: Balance's tilt cap with its base at `base` (pose): `glide_tilt` GLIDE_RAMP mm and more past
        GLIDE_NEAR from home (below it, or sideways: catching/intercept.py), its own cap nearer, linear between."""
        full = getattr(getattr(self.balance.policy, "spec", None), "tilt_max", np.inf)
        off = max(self.base[2] - base[2], float(np.hypot(*(np.asarray(base[:2]) - self.base[:2]))))
        f = np.clip(1 - (off - GLIDE_NEAR) / GLIDE_RAMP, 0.0, 1.0)
        return float(self.spec.glide_tilt + f * (full - self.spec.glide_tilt))

    def tilt_cap(self, full: float) -> float:
        """deg: the tilt limit in force (the pages' Ball panel): `full` until the hand-off, then the glide's
        cap at the base's z now (pose: glide_tilt below home, back to full near it)."""
        return full if self.handed is None else min(full, self._glide_cap(self.balance.base))

    def _resting(self, t: float) -> bool:
        """The plan is still at t and ends still (the dock's ease ends in a cruise at rest)."""
        return (max(map(abs, self.path.state[1:])) < STILL and abs(self.path.at(t, 1)) < 1e-6
                and abs(self.path.at(t, 2)) < 1e-6)

    def _glided(self, t: float) -> np.ndarray:  # the base (pose) on the glide home at t
        return self._pose(self.glide.at(t))  # pyright: ignore[reportOptionalMemberAccess]  # handed: the hand-off set it

    def _pose(self, z: float) -> np.ndarray:
        pose = self.base.copy()
        pose[2] = z
        return pose

    def state(self, t: float) -> dict:
        """For the pages (host/report.py) at host time t: the phase, the pose z it waits at (zWait:
        the spec's, or wait_z's in force), the estimate (world mm, mm/s), the planned events still
        ahead {kind, t, v}."""
        if self.handed is not None:
            return {"phase": "balancing", "handed": self.handed, "caught": len(self.hand_offs),
                    "zWait": self.spec.z_wait}
        est = self.flight.at(self.flight.t) if self.flight.x is not None else {"ok": False}
        ahead = [{"kind": e["kind"], "t": e["t"], "v": abs(e.get("v_ball", 0.0))} for e in self.events
                 if e["t"] > t]
        phase = ("approaching" if self.approach is not None else "seated" if self.seated is not None
                 else "planned" if ahead else "watching" if est["ok"] else "waiting")
        return {"phase": phase, "caught": len(self.hand_offs), "zWait": self.spec.z_wait, "events": ahead,
                "est": None if not est["ok"] else
                {"t": est["t"], "pos": est["pos"].tolist(), "vel": est["vel"].tolist(), "landed": est["landed"]}}

    def pose(self, t: float, host) -> np.ndarray:
        pose = self._next(t, host)
        if self.blend is not None:  # a re-arm from Balance: its last pose eased into Catch's
            t0, p0 = self.blend
            u = (t - t0) / BLEND
            if u >= 1:
                self.blend = None
            else:
                w = u * u * (3 - 2 * u) if u > 0 else 0.0
                pose = p0 + w * (pose - p0)
        return pose

    def _next(self, t: float, host) -> np.ndarray:
        if self.handed is not None:
            base = self._glided(t + self.spec.lag)
            self.balance.base = base
            pose = self.balance.pose(t, host)
            tilt = float(np.hypot(*(pose[3:5] - base[3:5])))
            cap = self._glide_cap(base)
            if tilt > cap:  # below home: less tilt (continuous in z: a step in the cap is a step in the pose)
                pose = base + (pose - base) * (cap / tilt)
            if (self.balance.est.x is None and np.abs(pose - base).max() < 1e-6  # forgotten, plate level,
                    and t + self.spec.lag >= self.glide.t):  # at home
                self._rearm(t, base[2])
                return self._next(t, host)
            return pose
        if self.approach is not None:  # going to the base first: nothing to catch yet
            plan, ta = self.approach
            if t - ta < plan.T:
                return np.asarray(plan(t - ta), float)
            self.approach = None
            self.path = Path(float(self.base[2]), t).to(t + self.spec.rise, (self.spec.z_wait, 0, 0))
        t0 = time.perf_counter()
        if self.path is None:
            if np.abs(np.delete(host.setpoint - self.base, 2)).max() > 1e-6:
                raise ValueError(f"Catch starts level at the base's x, y, yaw: setpoint {host.setpoint}")
            self.path = Path(float(host.setpoint[2]), t).to(t + self.spec.rise, (self.spec.z_wait, 0, 0))
        if self.pending and t >= self.pending[0]:
            _, self.path, self.events = self.pending
            self.pending = None
        f = self.flight
        if f.x is not None and t - f.seen > f.spec.lost and self.pending is None and self._resting(t):
            self._rearm(t, self.path.at(t))  # gone before it sat
        if self.low and self._resting(t) and self.pending is None:  # as of the last frame: no propagation per tick
            self.seated = t if self.seated is None else self.seated
            if t - self.seated >= self.spec.seat_s:
                self._hand_off(t, host, self.flight.at(t))
                pose = self._next(t, host)  # Balance, about the glide's base
                self.stats["tick_s"].append(time.perf_counter() - t0)
                return pose
        else:
            self.seated = None
        pose = self._pose(self.path.at(t + self.spec.lag))
        self.stats["tick_s"].append(time.perf_counter() - t0)
        return pose

    def frame(self, f, host) -> None:
        if self.handed is not None:
            seen = f.px is not None and self.balance.aloft(f, *host.belief(f.t), INCOMING_MM)  # pyright: ignore[reportCallIssue]  # belief is (R, x)
            self.incoming = self.incoming + 1 if seen else 0
            if self.incoming < INCOMING_N:
                self.balance.frame(f, host)
                return
            self.blend = (host.t, host.setpoint.copy())  # a new ball in flight: Catch's again, from here
            self._rearm(host.t, float(host.setpoint[2]))
        self.seen = f
        if f.px is None or self.path is None or self.ext_only:  # (approaching: no plan to read the plate from;
            return  # ext_only: the flight is the external cameras', host/extfeed.py)
        R, _ = host.belief(f.t)
        self.flight.frame(f, R)
        if self.flight.x is not None:
            zs, vs = self._surface(self.flight.t)
            x = self.flight.x
            self.low = x[2] - self.r - zs + (x[5] - vs) ** 2 / (2 * 9810.0) < HAND_HOP
        self._plan(max(f.ready, host.t))

    def _plan(self, now: float) -> None:
        s, est = self.spec, self.flight.at(now)
        planned = self.pending[2] if self.pending else self.events  # what will be in force (a pending plan's)
        ahead = planned[-1] if planned and planned[-1]["t"] > now else None
        n_min = s.n_refine if ahead and ahead.get("predicted") else s.n_min
        if (not est["ok"] or est["landed"] or est["n"] < n_min or est["sigma_vz"] > s.sigma_vz
                or est["bounces"] != self.flight.bounces):  # a bounce since the last frame: not seen yet
            return
        zb, vz = est["pos"][2] - self.r - self.z_off, est["vel"][2]
        z, vp, _ = (self.path.at(now, d) for d in range(3))
        if self._resting(now) and zb - z + max(vz - vp, 0.0) ** 2 / (2 * 9810.0) < SETTLED_HOP:
            return  # a hop too small to plan (catching/oracle.py SETTLED_HOP): the plate waits it out
        # (one below HAND_HOP is still planned while there is time: not planning them landed balls at up to
        # 780 mm/s instead of 440, hops 10 mm instead of 6.6 (gates sample))
        phase = (self.flight.resets, est["bounces"])  # a ball forgotten and seen again is a new flight
        if phase == self.phase or (ahead and ahead.get("predicted")):  # planned: refine while far enough
            if ahead is None or ahead["t"] - now < s.commit + s.plan_delay:
                return
            if phase != self.phase:  # the touch's predicted dock: this flight's first plan refines it
                self.done = len(planned) - 1
        else:
            self.done = len(planned)
        t_in = now + s.plan_delay
        base = self.pending[1] if self.pending else self.path
        new = path_until(base, t_in + s.lag)
        t, b, v = flight(zb, vz, self.ball, now)
        events = planned[:self.done]
        t0 = time.perf_counter()
        try:
            replan(new, t, b, v, self.ball, events, rest=base, lag=s.lag)
        except ValueError:
            self.stats["failed"] += 1
            return
        finally:
            self.stats["plan_s"].append(time.perf_counter() - t0)
        cut = t_in + s.lag
        if max(abs(new.at(cut, d) - base.at(cut, d)) for d in range(3)) > 1e-6 * (1 + abs(base.at(cut, 2))):
            self.stats["jumps"] += 1  # it would step the setpoint where it takes over: never sent
            return
        if ahead and ahead["kind"] == "dock" and events[-1]["kind"] != "dock":
            return  # a dock in force beats a touch or hold planned too late to dock: keep it
        self.stats["plans"] += 1
        self.phase = phase
        # cut from a pending plan (frames come 8.3 ms apart, plans take 10 ms) it is that plan up to t_in + lag:
        # in force when that one would have been (in force only at t_in, the path jumped 7 mm in a tick)
        self.pending = (self.pending[0] if self.pending else t_in, new, events)

    def _rearm(self, t: float, z: float) -> None:
        self.past.append((self.path, self.events))
        self.flight.reset()
        self.path = Path(z, t).to(t + self.spec.rise, (self.spec.z_wait, 0, 0))
        self.pending, self.events, self.done, self.phase, self.seated, self.low = None, [], 0, None, None, False
        self.handed = self.glide = None
        self.incoming = 0

    def _hand_off(self, t: float, host, est: dict) -> None:
        self.balance.take(t, host, est)
        z, z1 = self.path.at(t), self.base[2]
        self.glide = Path(z, t).to(t + max(1.875 * abs(z1 - z) / self.spec.glide, 0.05), (z1, 0, 0))
        self.handed = t
        self.hand_offs.append(t)
