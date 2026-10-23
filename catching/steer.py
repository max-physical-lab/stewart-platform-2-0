"""Steering at the impact: a small tilt at each planned touch sends the bounce back over home.

A contact with closing speed v_rel on a plate whose normal leans n (xy, the small-angle tilt)
changes the ball's sideways velocity by (1+e)·v_rel·n (frictionless impact: catching/impact.py).
The plate's true normal is the commanded one plus the level error the host does not know
(montecarlo's ±1.5°: a 1 m drop's 4 m/s touch on 1.8° throws the ball 0.23 m/s sideways, 0.16 m
over its next 0.7 s flight, past what the slide can follow: catching/slide.py reach). So:
- at each planned touch: n_cmd = (v_des − v_l) / ((1+e)·v_rel) − θ, where v_l is the flight's
  sideways velocity, v_des lands the next contact over home (pose x, y 0) over the bounce's own
  flight time (the slide follows the ball), or 0 when that flight is under T_HOME (a ball rolling home at
  V_DES at the hand-off ran off the plate: Balance centres it), θ the level error estimated so far; |n_cmd| ≤ TILT_MAX;
- the tilt is a quintic per normal component (and the lift n·c that keeps the contact point c at
  its height), replanned from where it is (no step), at n_cmd from the contact to HOLD past it,
  back to level over RAMP; the heave, slide and tilt together within the cranks' rate share
  (catching/slide.py CRANK_SHARE), else the tilt halves (twice), else none;
- the contact aimed at is the next heave plan's first, or, on frames without one, the one the heave in force
  meets (EARLY: a flight's first plan waits for σ_vz ≤ 80 mm/s, from 2 m 33 ms before the contact, too late
  to tilt: 40 of 78 lost throws met a contact untilted);
- after it, θ learns from what the next flight shows, once seen well and across the slip only (_learn):
  θ ← θ + GAIN·(Δv_l/((1+e)·v_rel) − n_cmd − θ).

SteerCatch is InterceptCatch with that tilt; the heave plan, its band and the slide are unchanged.
"""

from __future__ import annotations

import math

import numpy as np

from .intercept import InterceptCatch
from .slide import contact_xy, crank_ok
from .oracle import path_until
from .plan import flight
from .traj import Path

TILT_MAX = math.sin(math.radians(4.0))  # |n| commanded (the reach table is the level plate's)
RAMP_MIN = 0.06  # s: the shortest ramp to the contact's tilt (shorter: not steered)
RAMP = 0.08  # s back to level after it
HOLD = 0.01  # s past the contact
GAIN = 0.7  # of each bounce's reading of the level error
MIN_V = 300.0  # mm/s closing speed below which a contact is not steered (a dock: nothing to push with)
V_DES = 300.0  # mm/s: the largest sideways speed aimed for
T_HOME = 0.2  # s: a bounce's flight shorter than this (a hop under ~50 mm, the hand-off near) is aimed still, not home
DT = 0.005  # s between the crank-rate checks
SLIP_MIN = 50.0  # mm/s sideways at a contact above which θ learns across it only (_learn)
EARLY = True  # steer the contact the heave in force meets on frames without a new plan
EARLY_SIGMA = 400.0  # mm/s: σ_vz an early aim needs (Catch plans at 80: from 2 m that is 33 ms before the contact)
CARRY = True  # the tilt carried on to the next contact when that comes within CARRY_T (its own aim may come too late)
CARRY_T = 0.3  # s


def meets(path: Path, t: np.ndarray, zb: np.ndarray, t0: float) -> float | None:
    """When the ball's flight (t, its bottom zb: catching/plan.py flight) first comes down to the heave `path` after
    t0 (it holds its last state after its end: Path.at's), None: not within the flight's grid."""
    k = t >= t0
    t, zb = t[k], zb[k]
    if not t.size:
        return None
    z0, v0, t1 = path.tail()
    z = z0 + v0 * (t - t1)
    if t1 > t[0]:
        ts, zz = path.span(t[0])
        z = np.where(t <= t1, np.interp(t, ts, zz[0]), z)
    hit = np.flatnonzero(zb <= z)
    return float(t[hit[0]]) if hit.size else None


def capped(nx: float, ny: float) -> tuple[float, float, bool]:
    """The tilt's normal (xy) within TILT_MAX, its direction kept; and whether it was past it (the plans keep it on
    _rates_ok's 5 ms samples; between them a quintic peaked 0.002° over)."""
    n = math.hypot(nx, ny)
    return (nx * TILT_MAX / n, ny * TILT_MAX / n, True) if n > TILT_MAX else (nx, ny, False)


class SteerCatch(InterceptCatch):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.theta = np.zeros(2)  # the level error's normal (xy) as learned
        self.tilt: tuple | None = None  # (n x, n y, lift) paths in force
        self.last: tuple | None = None  # (flight phase, v_l, n_cmd, v_rel) of the last steered contact
        self.learn: tuple | None = None  # the same, its contact behind: θ reads it off the next flight (_learn)
        self.U: tuple | None = None  # (flight resets, from bounce, U): the ball's rolling speed (v + k·ωr)/(1+k) as the
        # aims left it (no camera sees the spin; the impulse along the slip does not change U, the tilt's normal one does)
        self.stats["steer_n_max"] = 0.0  # |n| of the largest tilt planned, before _next's clamp (bound: TILT_MAX)
        self.stats["steer_clamps"] = 0  # ticks _next clamped it (a plan past TILT_MAX between _rates_ok's samples)

    def _next(self, t: float, host) -> np.ndarray:
        """InterceptCatch's pose with the tilt: in _next, so the hand-off's blend covers it (the blend starts
        from the last setpoint, the tilt in it: added again after it, the tilt doubled in a tick). Not past the
        hand-off: Balance's cap governs the plate from there (its glide cap, the glide's feedforward on it), and
        the blend (host/catch.py BLEND) eases the tilt in its first pose out."""
        pose = super()._next(t, host)
        if self.tilt is not None and not self.depth and self.handed is None:
            s = t + self.spec.lag
            nx, ny, lift = (p.at(s) for p in self.tilt)
            self.stats["steer_n_max"] = max(self.stats["steer_n_max"], math.hypot(nx, ny))
            nx, ny, clamped = capped(nx, ny)
            self.stats["steer_clamps"] += clamped
            pose[4] += math.degrees(math.asin(nx))  # pitch: the normal toward +x
            pose[3] -= math.degrees(math.asin(ny))  # roll: toward +y
            pose[2] += lift
        return pose

    def _rates_ok(self, tilt, t0: float, t1: float, heave: Path) -> bool:
        """The heave, the slide and the tilt together within the cranks' reach and rate share (catching/slide.py
        crank_ok), and the tilt within TILT_MAX all along: a replan cut from a ramp mid-way inherits its acceleration, and
        a long quintic from there overshot to 11° commanded (once |n| 1.66: asin raised; h 4000, 7116811d sensitivity rows)."""
        xs, ys = self._slide_paths()
        poses, rates = [], []
        for s in np.arange(t0, t1, DT):
            nx, ny, lift = (p.at(s) for p in tilt)
            if math.hypot(nx, ny) > TILT_MAX:
                return False
            poses.append((xs.at(s) if xs else 0.0, ys.at(s) if ys else 0.0, heave.at(s) + lift,
                          -math.degrees(math.asin(ny)), math.degrees(math.asin(nx)), 0.0))
            rates.append((xs.at(s, 1) if xs else 0.0, ys.at(s, 1) if ys else 0.0, heave.at(s, 1) + tilt[2].at(s, 1),
                          -math.degrees(tilt[1].at(s, 1)), math.degrees(tilt[0].at(s, 1)), 0.0))
        return crank_ok(np.array(poses), np.array(rates))

    def _recheck(self, pending) -> None:
        """A new heave plan under the tilt in force: still within the cranks' rate and reach, else the tilt
        eases back to level from the new plan's start (planned against the old heave, it may not stand on this)."""
        t_in, path, _ = pending
        cut = t_in + self.spec.lag
        assert self.tilt is not None
        end = max(p.t for p in self.tilt)
        if end <= cut or self._rates_ok(self.tilt, cut, end, path):
            return
        self._level(cut, path)

    def _level(self, cut: float, heave: Path) -> None:
        """The tilt in force eased back to level from `cut`: over RAMP, else RAMP/2 (cut mid-ramp, the ease inherits
        its rate: a −max→+max ramp cut mid-way peaked 1.05 TILT_MAX over RAMP), each checked like a plan; neither
        passing, over RAMP (the _next clamp bounds it)."""
        assert self.tilt is not None
        eased = None
        for T in (RAMP, RAMP / 2):
            eased = tuple(path_until(p, cut).to(cut + T, (0, 0, 0)) for p in self.tilt)
            if self._rates_ok(eased, cut, cut + T, heave):
                break
        else:
            eased = tuple(path_until(p, cut).to(cut + RAMP, (0, 0, 0)) for p in self.tilt)
        self.tilt, self.last = eased, None

    def _learn(self, est: dict) -> None:
        """θ from the last steered contact, read off the flight after it once that is seen as well as Catch needs to
        plan it (n_min frames, σ_vz): its first estimates still carry the incoming sideways velocity (the filter's bounce
        is frictionless), and read at once they taught θ ≈ GAIN·n_cmd (59 of 78 lost throws learned > 0.5° against a
        true ≤ 0.09°). Across the slip only when there is one: friction acts along it and the plant's tangential
        impulse is not the touch law's (a 2 m drop's took 58 of Routh's 141 mm/s), so along it the reading is friction."""
        phase = (self.flight.resets, est["bounces"])
        if self.last and self.last[0] != phase:  # its contact is behind: U is the aim's from the flight after it on
            self.learn, self.last = self.last, None
            self.U = (self.learn[0][0], self.learn[0][1] + 1, self.learn[4])
        if self.learn is None or est["bounces"] != self.flight.bounces:
            return
        (resets, b), v_l, n_cmd, v_rel, _ = self.learn
        if phase != (resets, b + 1):  # not the flight right after it (another bounce first, a reset): nothing to read
            self.learn = None
            return
        if est["n"] < self.spec.n_min or est["sigma_vz"] > self.spec.sigma_vz:
            return
        r = (est["vel"][:2] - v_l) / ((1 + self.ball.restitution) * v_rel) - n_cmd - self.theta
        slip = np.linalg.norm(v_l)
        if slip > SLIP_MIN:
            r -= (r @ v_l) * v_l / slip ** 2
        self.theta += GAIN * r
        self.learn = None

    def _replan(self, now: float) -> None:  # (InterceptCatch._plan times it whole)
        before = self.pending
        est0: dict = self.flight.at(now) if self.flight.x is not None else {"ok": False}
        if est0["ok"]:
            self._learn(est0)
        super()._replan(now)
        if self.pending is not None and self.pending is not before and self.tilt is not None:
            self._recheck(self.pending)
        if not est0["ok"] or est0["landed"]:
            return
        t, zb, v = flight(est0["pos"][2] - self.r - self.z_off, est0["vel"][2], self.ball, now)
        if self.pending is not None and self.pending is not before:  # a new heave plan: its first contact
            t_in, path, events = self.pending
            first = next((e for e in events if e["t"] > t_in), None)
            if first is None or first["kind"] == "dock":
                return
            tc = first["t"]
        else:  # none: the contact the heave in force meets (EARLY: a flight's first plan waits on σ_vz)
            t_in = now + self.spec.plan_delay
            path = self.pending[1] if self.pending else self.path
            if (not EARLY or path is None or est0["sigma_vz"] > EARLY_SIGMA or est0["bounces"] != self.flight.bounces
                    or (tc := meets(path, t, zb, t_in)) is None):
                return
        cut = t_in + self.spec.lag
        if tc - cut < RAMP_MIN:
            return
        u = path.at(tc, 1)
        v_rel = u - float(np.interp(tc, t, v))
        if v_rel >= MIN_V:
            self._steer_at(est0, path, cut, tc, u, v_rel, float(np.interp(tc, t, zb)))

    def _steer_at(self, est0: dict, path: Path, cut: float, tc: float, u: float, v_rel: float, zc: float) -> None:
        """The tilt for the contact at tc (closing speed v_rel, the plate's heave speed u there), and carried on to the
        next one (CARRY): from `cut`, where the tilt in force is, at the largest share of the way to the aim that the
        cranks allow (the carry at the full aim only)."""
        e, k = self.ball.restitution, self.ball.k
        T = 2 * (u + e * v_rel) / 9810.0  # the bounce's flight (under T_HOME: aimed still, T unused)
        xs, ys = self._slide_paths()
        plate = np.array([xs.at(tc), ys.at(tc)]) if xs is not None and ys is not None else self.base[:2].copy()
        p_c = contact_xy(est0, tc) - self.home_xy  # pose x, y of the contact
        v_l = np.asarray(est0["vel"][:2], float)
        phase = (self.flight.resets, est0["bounces"])
        U_in = v_l / (1 + k)  # a flight from the release: no spin
        if self.U is not None and self.U[0] == phase[0] and phase[1] >= self.U[1]:  # (unsteered contacts keep it)
            U_in = self.U[2]
        if T >= T_HOME:  # lands the next contact over home (the slide follows the ball)
            v_des = -p_c / T
            v_des *= min(1.0, V_DES / max(np.linalg.norm(v_des), 1e-9))
            n = (v_des - v_l) / ((1 + e) * v_rel) - self.theta
        else:  # a low hop: the ball handed over still: its rolling speed U nulled (friction does not change it)
            n = -(1 + k) * U_in / ((1 + e) * v_rel) - self.theta
        n *= min(1.0, TILT_MAX / max(np.linalg.norm(n), 1e-12))
        c = p_c - plate
        old = self.tilt or tuple(Path(0.0, cut - 1e-3).cruise(cut) for _ in range(3))
        now_n = np.array([old[0].at(cut), old[1].at(cut)])
        nxt = self._next_contact(path, tc, zc, u + e * v_rel) if CARRY else None
        for scale, carry in ((1.0, nxt is not None), (1.0, False), (0.5, False), (0.25, False)):
            m = now_n + scale * (n - now_n)
            U_out = U_in + (1 + e) * v_rel * (m + self.theta) / (1 + k)  # (the true normal: the command plus the level)
            new = [path_until(p, cut).to(tc, (g, 0, 0)).cruise(tc + HOLD) for p, g in zip(old, (m[0], m[1], float(m @ c)))]
            end = tc + HOLD
            if carry and nxt is not None:
                t2, v2 = nxt
                n2 = -(1 + k) * U_out / ((1 + e) * v2) - self.theta
                n2 *= min(1.0, TILT_MAX / max(np.linalg.norm(n2), 1e-12))
                new = [p.to(t2, (g, 0, 0)).cruise(t2 + HOLD) for p, g in zip(new, (n2[0], n2[1], float(n2 @ c)))]
                end = t2 + HOLD
            new = tuple(p.to(end + RAMP, (0, 0, 0)) for p in new)
            if self._rates_ok(new, cut, end + RAMP, path):
                self.tilt = new
                self.last = (phase, v_l, m, v_rel, U_out)
                return
        if self.tilt is not None and max(p.t for p in self.tilt) > cut:  # none fits: not the last aim (its contact's),
            self._level(cut, path)  # level from here

    def _next_contact(self, path: Path, tc: float, zc: float, up: float) -> tuple[float, float] | None:
        """(t, closing speed) of the contact after the one at tc (the ball's bottom at zc, leaving at `up` mm/s) on the
        heave in force, if it is one to steer: soon enough that the next flight's own aim may come too late (CARRY_T)
        and not a dock (MIN_V); None otherwise."""
        t, zb, vb = flight(zc, up, self.ball, tc)
        t2 = meets(path, t, zb, tc + HOLD)
        if t2 is None or t2 - tc > CARRY_T:
            return None
        v2 = path.at(t2, 1) - float(np.interp(t2, t, vb))
        return (t2, v2) if v2 >= MIN_V else None
