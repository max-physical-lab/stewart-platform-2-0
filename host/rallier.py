"""Wall rally: the host keeps hitting the ball against a wall, strike -> wall -> strike, without end (docs/rally.md).

Return (host/returner.py) with the rally's pieces:
- the planner: rally/plan.py RallyPlanner — every strike deadbeat on the next contact (off the wall, back down onto
  the plate's center: rally/orbit.py Setup), from the incoming ball's estimate;
- the filter: host/wallflight.py WallFlight — its predictions and frames go through the wall;
- the next ball before the camera sees it: once a strike's contact is past (`reseed` s), the filter is restarted on
  that strike's own outcome (its contact point, v', σ `seed_p`, `seed_v`, n_min frames' worth: plannable at once,
  host/wallflight.py reseed), the spin hint the strike's spin out; frames exposed before the contact are not the
  new flight's (they still feed the κ fit, host/retlearn.py, which gets the strike's contact itself). Only a strike
  that connects is reseeded on: the filter's ball predicted at the contact within CONNECT mm of the strike's; and the
  seeded ball must be the one the camera sees: of its first frames, CONFIRM more than PHANTOM_MM off it before CONFIRM
  within forget it (a phantom: the filter restarts on the frames, its plans dropped; a tight normalized-innovation
  gate fired on 5–40 % of good strikes);
- e_w and the wall's place learned (host/wallearn.py): `ew_frames` frames after each wall bounce the filter's state,
  flown back to the bounce, against the one it had before gives an observation of e_w (σ `ew_obs`) and of the face's
  offset (σ `wall_obs` mm), each fused with the prior (the setup's: σ `ew_prior`, `wall_prior` mm); the planners and
  the filter take them;
- recovery (`fallback`): when the rally's strike does not plan, rally/plan.py Dribble — a soft hit straight up
  onto the plate's center (no wall) — buys a period; the next ball comes down vertically, as the serve's.
The loop never ends; a ball gone (unseen for the filter's `lost` s with the plan done) is waited for again, as Return.
The serve: a ball dropped onto the plate (rally/trial.py) is planned as any incoming ball.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from balance.ball import Ball
from balance.camera import Camera
from rally.orbit import Setup
from rally import nbwall
from rally.plan import Dribble, RallyPlanner
from returning.restitution import Restitution
from returning.strike import normal, strike

from .flight import FlightSpec
from .returnbits import ReturnSpec
from .returner import RADIUS, WINDOW, Return
from . import wallearn
from .rallybits import share as _share, trim as _trim
from .wallflight import WallFlight


@dataclass(frozen=True)
class RallySpec(ReturnSpec):
    zone: float = 0.0  # (Return's aim ring around the target: the rally's target is the next contact, kept)
    early: bool = False  # (no pitcher)
    plan_delay: float = 0.04  # s (Return 0.015): off the tick a rally plan takes p50 18 / p99 43 ms on a loaded oscar; its
    # ball is planned ~0.7 s ahead (reseed), so a later plan costs only the last refinement (commit + plan_delay before contact)
    level: bool = True  # the level learned (host/level.py) from the contacts of balls not spinning (SPIN0: the serve,
    # a ball after a lost one) and trimmed between strikes (may_trim); its fit takes the incoming spin as 0
    reseed: float = 0.004  # s after the strike's contact
    seed_p: float = 10.0  # mm
    seed_v: float = 120.0  # mm/s (≤ sigma_vz: plannable at once)
    ew_learn: bool = True
    ew_prior: float = 0.05  # relative σ of the setup's e_w
    ew_obs: float = 0.03  # relative σ of one bounce's observation
    ew_frames: int = 12
    wall_learn: bool = True
    wall_prior: float = 5.0  # mm: the taped distance's σ (docs/bringup.md §5.2)
    wall_obs: float = 3.0  # mm: one bounce's observation
    fallback: bool = True
    fallback_lead: float = 0.2  # s: the recovery is planned only when the ball is this close to the strike's band
    lift: bool = True  # the filter's model with the hint spin's Magnus (host/wallkernel.py), its P grown on a frame far
    # outside it (host/wallflight.py _prior) and a wall bounce it turned short of snapped (_snap) (docs/rally.md §4.7)
    accel: float = 20.0  # mm/s^1.5: the filter's white acceleration noise (Return's 200 covers spin it does not know)
    noise_learn: bool = True  # the frames' noise learned off their 4th differences (host/wallearn.py Noise)
    aim_learn: bool = True  # the landing's bias learned hit to hit, each strike aimed against it (host/wallearn.py Aim)
    tilt_learn: bool = True  # the camera mount's tilt read off the serve's fall, past a 3σ gate (host/camtilt.py)


RSPEC = RallySpec()
KEEP_S = 2.0  # s of the plate's path history kept (the κ and level fits read it SPAN ≈ 0.3 s back)
TRIM_LEAD = 0.35  # s: the trim (spec.level) holds still this long before a strike's contact and through its window
SPIN0 = 1.0  # rad/s: a ball spinning less is the level fit's (host/level.py takes the incoming spin as 0): the serve's
# (a ball found again after one was lost spins as it does, unknown: never the level's)
CONNECT = 50.0  # mm: the filter's ball at the contact this close to the strike's: it connects (the plate's 140 mm radius)
AIM_DT = 0.08  # s: a strike this close to when the one before planned it to come down is that one's landing
CONFIRM, PHANTOM_MM = 2, 60.0  # frames; mm off the seeded ball past which a frame is not it (a good strike's outcome is
# off by a few mm in its first 50 ms: the next contact, 0.77 s on, 16 mm rms)


class Rally(Return):
    # off the tick (catching/offtick.py `offtick(Rally)`, Return's hooks): the tick thread's own besides Return's, the
    # planners the worker may change (their spin) kept the tick's, and the fallback's count sent back with Return's
    OFF_KEEP = Return.OFF_KEEP | {"reseeded", "ew_used", "seeded", "confirm", "wd", "bias", "T0"}
    OFF_LOCAL = ("planner", "dribble")
    COUNTS = ("fallback",)
    spec: RallySpec  # (Return's, the rally's kinds)
    flight: WallFlight
    planner: RallyPlanner

    def __init__(self, ball: Ball, cam: Camera, setup: Setup, spec: RallySpec = RSPEC,
                 flight_spec: FlightSpec = FlightSpec(), approach=None, base=None, glide=None):
        super().__init__(ball, cam, cam.center, spec, flight_spec, approach, base, glide)  # (the target: the planner's)
        self.setup, self.spec = setup, spec
        self.planner = RallyPlanner(ball, self.planner.law, setup, cam.center, cam.plate_top, RADIUS)
        self.dribble = Dribble(ball, self.planner.law, setup, cam.center, cam.plate_top, RADIUS)
        _share(self.dribble, self.planner)
        self.target = self.planner.T
        self.flight = WallFlight(cam, ball, self._surface, replace(flight_spec, accel=spec.accel), setup.wall,
                                 cam.center)
        self.flight.lift = self.flight.adapt = spec.lift
        self.flight.tilt_learn, self.flight.on_turn = spec.tilt_learn, self._turn
        if spec.noise_learn:
            self.flight.noise = wallearn.Noise((flight_spec.px, flight_spec.d_px))
        self.bias = wallearn.Aim() if spec.aim_learn else None  # (Return's `aim` is its zone's)
        self.T0 = self.planner.T.copy()
        self.kappa = Restitution(self.planner.law)
        self.kappa.c = self.flight.c
        self.seeded, self.reseeded = -np.inf, None
        self.ew = (setup.wall.e, (spec.ew_prior * setup.wall.e) ** 2)  # (mean, variance)
        self.ew_used: tuple | None = None
        self.wd = (0.0, spec.wall_prior ** 2)  # the face's offset from the setup's (mm along its normal), variance
        self.flight.d_sigma = spec.wall_prior
        self.confirm: list | None = None  # [consistent, inconsistent] frames of a reseeded flight not yet confirmed
        self.stats.update({"fallback": 0, "dribbles": 0, "reseed": 0, "ew": [], "wall": [], "unseeded": 0,
                           "phantom": 0, "bias": []})  # (fallback: dribbles planned)

    def pose(self, t: float, host) -> np.ndarray:
        n = self.struck
        out = super().pose(t, host)
        if self.struck > n:
            self.stats["dribbles"] += getattr(self.past[-1], "kind", "rally") == "dribble"  # (executed)
            for paths in (self.paths, self.pending[1] if self.pending else None):
                _trim(paths, t - KEEP_S)
        st = self.strike
        if st is not None and st is not self.reseeded and t >= st.t_c + self.spec.reseed:
            self._reseed(st, host)
        return out

    def _reseed(self, st, host) -> None:
        law, est = self.planner.law, self.flight.at(st.t_c)
        self.reseeded = st
        if not est["ok"] or self._miss(st) > CONNECT:
            self.stats["unseeded"] += 1  # (the ball the filter has does not meet this strike: no outcome to seed)
            return
        known = self.flight.spin_known or not self.past  # (the serve: dropped still; a ball found again: unknown)
        w_in = est["spin"] if est["ok"] else np.zeros(3)  # (the incoming spin as planned: the filter's through the wall)
        w = strike(st.v_in * 1e-3, w_in, normal(np.radians(st.theta), np.radians(st.phi)), st.u * 1e-3, law,
                   self.ball)["w"]
        self.flight.spin = w
        self.flight.bounces = 0
        self.flight.reseed(st.t_c, st.C, st.v_out, self.spec.seed_p, self.spec.seed_v, self.spec.n_min)
        self.seeded, self.confirm = st.t_c, [0, 0]
        self.stats["reseed"] += 1
        self._learn_aim(st)
        self._new_flight()
        if self.spec.learn:  # the strike's contact for the κ fit (host/retlearn.py: its frames around it)
            trim = None if host is None or host.trim is None else host.trim - (0.0 if host.cal is None else host.cal)
            spun = np.linalg.norm(w_in) >= SPIN0 or not known
            self.contacts.append((st.t_c, 0 if self.spec.level and not spun else 1, self.paths, trim))

    def _turn(self, Rd) -> None:
        """The frames kept for the contacts' fits (host/retlearn.py) turned with a new mount tilt."""
        e = self.cam.eye
        self.frames = type(self.frames)(((t, e + Rd @ (z - e), Rd @ C @ Rd.T) for t, z, C in self.frames),
                                        maxlen=self.frames.maxlen)

    def _learn_aim(self, st) -> None:
        """The landing's bias (host/wallearn.py Aim): strike st's incoming ball (its plan at near range) says where the
        strike before it came down against where that one aimed; the planner aims against the bias from now."""
        prev = self.past[-1] if self.past else None
        if (self.bias is None or prev is None or self.struck < 2 or getattr(prev, "aimed", None) is None
                or getattr(prev, "kind", "") != "rally" or getattr(st, "kind", "") != "rally"
                or abs(st.t_c - prev.t_c - prev.tf) > AIM_DT):
            return  # (the serve's strike, a dribble, a ball lost and found: not the deadbeat's steady landing)
        if self.bias.take(self.bias.landing(st.C, st.v_in, self.T0[2]) - prev.aimed[:2]):
            self.planner.T = self.T0 - np.array([*self.bias.b, 0.0])
            self.stats["bias"].append(self.bias.b.tolist())

    def _miss(self, st) -> float:
        """mm: the filter's ball nearest the strike's contact over its window (at t_c the prediction may already have
        bounced off the plan's plate: a ball that met the cruise early reads far at t_c)."""
        return min(float(np.linalg.norm(np.asarray(self.flight.at(st.t_c + dt)["pos"]) - st.C))
                   for dt in (-WINDOW / 2, -WINDOW / 4, 0.0, WINDOW / 4, WINDOW / 2))

    def _learn(self, f, R, reset: bool, host=None) -> None:
        """Return's; a contact the filter found while the ball spins is not the level's (its nth past the first)."""
        before = list(self.contacts)
        super()._learn(f, R, reset, host)
        if np.linalg.norm(self.flight.spin) >= SPIN0 or not (self.flight.spin_known or not self.past):
            self.contacts = [c if any(c is b for b in before) else (c[0], max(c[1], 1), *c[2:]) for c in self.contacts]

    def frame(self, f, host) -> None:
        if f.px is not None and self.paths is not None and f.t <= self.seeded:  # before the strike: not this flight's
            self.seen = f
            if self.spec.learn and f.d_px is not None and f.d_px > 0:
                R, _ = host.belief(f.t)
                self.frames.append((f.t, *self.flight.measure(f.px, f.d_px, R)))
            return
        phantom = (self.confirm is not None and f.px is not None and f.d_px is not None and f.d_px > 0
                   and self.paths is not None and self._confirm(f, host))
        super().frame(f, host)
        if phantom:  # (after the frame: the next one starts the filter over, a new flight for the learners too)
            self.stats["phantom"] += 1
            self.flight.reset()
            self._new_flight()
            self.pending = None
        if self.spec.ew_learn:
            self._ew()

    def _confirm(self, f, host) -> bool:
        """A reseeded flight's first frames: CONFIRM consistent ones confirm it; CONFIRM inconsistent first: a phantom."""
        assert self.confirm is not None
        z, Rm = self.flight.measure(f.px, f.d_px, host.belief(f.t)[0])
        self.confirm[int(self.flight.offset(f.t, z) > PHANTOM_MM)] += 1
        done, bad = self.confirm[0] >= CONFIRM, self.confirm[1] >= CONFIRM
        if done or bad:
            self.confirm = None
        return bad and not done

    def _ew(self) -> None:
        f = self.flight
        if f.wall_at is None or f.x is None or f.n < self.spec.ew_frames or self.ew_used == (f.resets, f.walls):
            return
        self.ew_used = (f.resets, f.walls)
        e_obs, d_obs = wallearn.observe(f, self.ball)
        if d_obs is not None and self.spec.wall_learn:
            m0 = self.wd[0]
            self.wd = wallearn.fuse(self.wd, m0 + d_obs, self.spec.wall_obs ** 2)  # (d_obs: off the face believed now)
            self.stats["wall"].append(m0 + d_obs)
            f.d += self.wd[0] - m0
            f.d_sigma = float(np.sqrt(self.wd[1]))
            for p in (self.planner, self.dribble):
                p.set_face(p.W[nbwall.D] + (self.wd[0] - m0) * 1e-3)
        if e_obs is None:
            return
        m, _ = self.ew = wallearn.fuse(self.ew, e_obs, (self.spec.ew_obs * self.setup.wall.e) ** 2)
        self.stats["ew"].append(e_obs)
        for p in (self.planner, self.dribble):
            p.set_wall(m)
        f.e = m

    def _plan(self, now: float) -> None:
        est = self.flight.at(now)  # (Return._plan's estimate: its spin for the planners, host/wallflight.py)
        if est["ok"]:
            self.planner.spin = self.dribble.spin = est["spin"]
        failed = self.stats["failed"]
        before = self.pending
        super()._plan(now)
        if self.pending is not before and self.pending is not None:
            self.pending[2].kind = "rally"  # pyright: ignore[reportAttributeAccessIssue]
            self.pending[2].aimed = self.planner.T.copy()  # pyright: ignore[reportAttributeAccessIssue]
            self.pending[2].t_est = float(est["t"])  # pyright: ignore[reportAttributeAccessIssue]  (the estimate's time)
        if not self.spec.fallback or self.stats["failed"] == failed or self.pending is not before:
            return
        planned = self.pending[2] if self.pending else self.strike
        if planned is not None and self.phase == self.flight.resets:
            return  # (this flight has a plan: kept)
        if not est["ok"] or self._lead(est) > self.spec.fallback_lead:
            return  # (the rally's own plan may still come with the next frames)
        main, self.planner = self.planner, self.dribble
        try:
            super()._plan(now)
        finally:
            self.planner = main
        if self.pending is not before and self.pending is not None:
            self.pending[2].kind = "dribble"  # pyright: ignore[reportAttributeAccessIssue]
            self.stats["fallback"] = self.stats.get("fallback", 0) + 1  # (off the tick: the worker's own counts, COUNTS)

    def may_trim(self) -> bool:
        """Return moves its trim only while waiting for a still ball; a rally never waits: between a strike's window
        and TRIM_LEAD s before the next contact (the ball off to the wall, the plate at home or going there; the trim
        ramps, host/host.py _retrim, host/level.py RAMP)."""
        st, last = self.strike, (self.past[-1].t_c if self.past else -np.inf)
        return self.now > last + WINDOW and (st is None or st in self.past or st.t_c - self.now > TRIM_LEAD)

    def _lead(self, est) -> float:
        """s until the estimated ball comes down into the strike's band (its center 80 mm over the contact): inf rising."""
        vz, dz = float(est["vel"][2]), float(est["pos"][2] - self.target[2] - 80.0)
        if vz >= 0.0 or self._before_wall(est):
            return np.inf
        g = 9810.0
        return float((vz + np.sqrt(vz * vz + 2 * g * max(dz, 0.0))) / g)

    def _before_wall(self, est) -> bool:
        """The estimate's ball is still going to the wall (closing on it). (The estimate only: off the tick the flight
        is catching/offwire.py Est.)"""
        return float(self.setup.wall.out() @ np.asarray(est["vel"], float)) < 0.0

    def state(self, t: float) -> dict:
        out = super().state(t)
        out["rally"] = {"fallback": self.stats["fallback"], "ew": self.ew[0], "wall": [self.setup.wall.distance,
                        self.setup.wall.azimuth], "height": self.setup.height}
        return out

