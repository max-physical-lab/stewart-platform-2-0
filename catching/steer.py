"""Steering at the impact: a small tilt at each planned touch sends the bounce back over home.

A contact with closing speed v_rel on a plate whose normal leans n (xy, the small-angle tilt)
changes the ball's sideways velocity by (1+e)·v_rel·n (frictionless impact: catching/impact.py).
The plate's true normal is the commanded one plus the level error the host does not know
(montecarlo's ±1.5°: a 1 m drop's 4 m/s touch on 1.8° throws the ball 0.23 m/s sideways, 0.16 m
over its next 0.7 s flight, past what the slide can follow: catching/slide.py reach). So:
- the aim at a touch, n_cmd = n_true − θ (θ the level error learned so far), |n_cmd| ≤ TILT_MAX:
  - a bounce whose flight lasts T_HOME or more: n_true = (v_des − v_l)/((1+e)·v_rel), v_l the flight's sideways
    velocity, v_des landing the next contact over home (pose x, y 0) over that flight (the slide follows the ball);
  - a low hop (the hand-off near): the rolling speed U = (v + k·ωr)/(1+k) nulled, n_true = −(1+k)·U/((1+e)·v_rel)
    (friction never changes U: the ball handed to Balance still once its slip is gone); U unknown (catching/steerlearn.py:
    a flight not traced to the release): n_true = 0, the plate leveled only;
- the tilt is a quintic per normal component (and the lift n·c that keeps the contact point c at
  its height), replanned from where it is (no step), at n_cmd from the contact to HOLD past it,
  back to level over RAMP; the heave, slide and tilt together within the cranks' rate share
  (catching/slide.py CRANK_SHARE), else the change from the tilt in force is scaled to 1/2, then 1/4 (relative:
  the share of the way to the aim, not of the aim), else the tilt eases back to level;
- CARRY: when the next contact comes within CARRY_T of this one and is no dock, the tilt goes on to it (that flight's
  own aim may come too late), U nulled there with the U this aim leaves and the contact point where the touch law sends
  the ball; tried at the full aim only;
- the contact aimed at is the next heave plan's first; a new plan whose first is a dock levels the tilt aimed at a
  contact it no longer has. EARLY: on frames without a new plan, the contact the heave in force meets, unless its next
  planned event is a dock, once σ_vz ≤ EARLY_SIGMA (a flight's first plan waits for σ_vz ≤ 80 mm/s, from 2 m 33 ms
  before the contact, too late to tilt: 40 of 78 lost throws met a contact untilted). σ_vz is its only gate: n_min
  frames too (as plans) lost 7 of 9 discordant pingpong vh 500 ψ 90 throws (−6.2 [−11.6, −1.8], +1 −8; the 25 ms
  it waits after a bounce are a low hop's aim);
- θ and U are read off the flights (catching/steerlearn.py).

SteerCatch is InterceptCatch with that tilt; the heave plan, its band and the slide are unchanged. Its counts
(COUNTS: stats, a trial's "counts") say which of these paths ran.
"""

from __future__ import annotations

import math

import numpy as np

from .intercept import InterceptCatch
from .slide import contact_xy, crank_ok
from .oracle import path_until
from .plan import flight
from .steerlearn import Reading
from .traj import Path

TILT_MAX = math.sin(math.radians(4.0))  # |n| commanded (8° tried, not in: docs/catching-frontier.md §2; off home the IK checks it, _rates_ok)
RAMP_MIN = 0.06  # s: the shortest ramp to the contact's tilt (shorter: not steered)
RAMP = 0.08  # s back to level after it
HOLD = 0.01  # s past the contact
MIN_V = 300.0  # mm/s closing speed below which a contact is not steered (a dock: nothing to push with)
V_DES = 300.0  # mm/s: the largest sideways speed aimed for
T_HOME = 0.2  # s: a bounce's flight shorter than this (a hop under ~50 mm, the hand-off near) is aimed still, not home
DT = 0.005  # s between the crank-rate checks
EARLY = True  # steer the contact the heave in force meets on frames without a new plan
EARLY_SIGMA = 400.0  # mm/s: σ_vz an early aim needs (Catch plans at 80: from 2 m that is 33 ms before the contact)
CARRY = True  # the tilt carried on to the next contact when that comes within CARRY_T (its own aim may come too late)
CARRY_T = 0.3  # s
CARRY_SEG = 2 * DT  # s: the carry's segment between the two holds at least (a _rates_ok sample inside it; 0: a quintic over 0 s)
OFF_N, OFF4_N = math.sin(math.radians(1.0)), math.sin(math.radians(4.0))  # tilts whose plate offset is kept (stats)
FITS = ((1.0, True, "carry"), (1.0, False, "full"), (0.5, False, "half"), (0.25, False, "quarter"))  # (scale, carry, count)
COUNTS = ("steer_early_aims", "steer_early_dropped_for_dock", "steer_dock_levels", "steer_carries", "steer_fit",
          "steer_u_unknown", "steer_theta_skipped")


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


def _within(n: np.ndarray) -> np.ndarray:
    return n * min(1.0, TILT_MAX / max(float(np.linalg.norm(n)), 1e-12))


class SteerCatch(Reading, InterceptCatch):
    COUNTS = COUNTS  # (catching/offwire.py: a worker's plan sends them back; catching/trial.py reports them)

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.theta = np.zeros(2)  # the level error's normal (xy) as learned
        self.tilt: tuple | None = None  # (n x, n y, lift) paths in force
        self.last: tuple | None = None  # (flight phase, v_l, n_cmd, v_rel, U_out, U_in) of the last steered contact
        self.learn: tuple | None = None  # the same, its contact behind: θ reads it off the next flight
        self.U: tuple | None = None  # (flight resets, from bounce, U): the ball's rolling speed (catching/steerlearn.py)
        self.aim: tuple | None = None  # (first contact, last contact (the carried one), EARLY) the tilt in force aims at
        self.stats["steer_n_max"] = 0.0  # |n| of the largest tilt planned, before _next's clamp (bound: TILT_MAX)
        self.stats["steer_clamps"] = 0  # ticks _next clamped it (a plan past TILT_MAX between _rates_ok's samples)
        self.stats["steer_off"] = self.stats["steer_off4"] = (0.0, None)  # (mm, pose) the farthest from home tilted (OFF_N, OFF4_N)
        self.stats.update({k_: {} if k_ == "steer_fit" else 0 for k_ in COUNTS})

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
            n = math.hypot(nx, ny)
            for key, n_min in (("steer_off", OFF_N), ("steer_off4", OFF4_N)):  # where the plate is when it tilts
                if n > n_min and (off := math.hypot(pose[0], pose[1])) > self.stats[key][0]:
                    self.stats[key] = (off, [float(x) for x in pose])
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
        self.tilt, self.last, self.aim = eased, None, None

    def _docked(self, cut: float, heave: Path) -> None:
        """A new plan whose first event after its start is a dock: a tilt aimed at a contact past `cut` is aimed at one
        the plan no longer has (EARLY's, or a carry's), and a dock under a tilt hands the ball over rolling: leveled from
        cut, or from the first aimed contact's hold when that contact is before cut (only the carry's is past it)."""
        if self.aim is None or self.tilt is None or self.aim[1] <= cut:
            return
        start = cut if self.aim[0] > cut else max(cut, self.aim[0] + HOLD)
        self._count("steer_dock_levels")
        if self.aim[2]:
            self._count("steer_early_dropped_for_dock")
        self._level(start, heave)

    def _replan(self, now: float) -> None:  # (InterceptCatch._plan times it whole)
        before = self.pending
        est0: dict = self.flight.at(now) if self.flight.x is not None else {"ok": False}
        if est0["ok"]:
            self._learn(est0)
            self._track_u(est0, now)
        super()._replan(now)
        new = self.pending is not None and self.pending is not before
        if new and self.tilt is not None:
            self._recheck(self.pending)
        if not est0["ok"] or est0["landed"]:
            return
        t, zb, v = flight(est0["pos"][2] - self.r - self.z_off, est0["vel"][2], self.ball, now)
        target = self._target(est0, now, new, t, zb)
        if target is None:
            return
        path, cut, tc, early = target
        if tc - cut < RAMP_MIN:
            return
        u = path.at(tc, 1)
        v_rel = u - float(np.interp(tc, t, v))
        if v_rel >= MIN_V:
            self._steer_at(est0, path, cut, tc, u, v_rel, float(np.interp(tc, t, zb)), early)

    def _target(self, est0: dict, now: float, new: bool, t: np.ndarray, zb: np.ndarray) -> tuple | None:
        """(heave, cut, contact time, EARLY) of the contact to aim at (module doc), None: none."""
        lag = self.spec.lag
        if new:  # a new heave plan: its first contact
            assert self.pending is not None
            t_in, path, events = self.pending
            first = next((e for e in events if e["t"] > t_in), None)
            if first is not None and first["kind"] == "dock":
                self._docked(t_in + lag, path)
            return None if first is None or first["kind"] == "dock" else (path, t_in + lag, first["t"], False)
        if not EARLY or est0["sigma_vz"] > EARLY_SIGMA or est0["bounces"] != self.flight.bounces:  # (not n_min: doc)
            return None
        t_in = now + self.spec.plan_delay  # none: the contact the heave in force meets
        path, events = (self.pending[1], self.pending[2]) if self.pending else (self.path, self.events)
        nxt = next((e for e in events if e["t"] > t_in), None)
        if path is None or (nxt is not None and nxt["kind"] == "dock") or (tc := meets(path, t, zb, t_in)) is None:
            return None
        return path, t_in + lag, tc, True

    def _steer_at(self, est0: dict, path: Path, cut: float, tc: float, u: float, v_rel: float, zc: float,
                  early: bool = False) -> None:
        """The tilt for the contact at tc (closing speed v_rel, the plate's heave speed u there), and carried on to the
        next one (CARRY): from `cut`, where the tilt in force is, at the largest share of the way to the aim that the
        cranks allow (the carry at the full aim only)."""
        e, k = self.ball.restitution, self.ball.k
        T = 2 * (u + e * v_rel) / 9810.0  # the bounce's flight (under T_HOME: aimed still, T unused)
        xs, ys = self._slide_paths()

        def plate(s: float) -> np.ndarray:
            return np.array([xs.at(s), ys.at(s)]) if xs is not None and ys is not None else self.base[:2].copy()
        p_c = contact_xy(est0, tc) - self.home_xy  # pose x, y of the contact
        v_l = np.asarray(est0["vel"][:2], float)
        phase = (self.flight.resets, est0["bounces"])
        U_in = self._u_in(phase)
        if T >= T_HOME:  # lands the next contact over home (the slide follows the ball)
            v_des = -p_c / T
            v_des *= min(1.0, V_DES / max(np.linalg.norm(v_des), 1e-9))
            n = (v_des - v_l) / ((1 + e) * v_rel) - self.theta
        elif U_in is not None:  # a low hop: the ball handed over still: its rolling speed U nulled
            n = -(1 + k) * U_in / ((1 + e) * v_rel) - self.theta
        else:  # U unknown: the plate leveled, no push
            n = -self.theta
            self._count("steer_u_unknown")
        n = _within(n)
        c = p_c - plate(tc)
        old = self.tilt or tuple(Path(0.0, cut - 1e-3).cruise(cut) for _ in range(3))
        now_n = np.array([old[0].at(cut), old[1].at(cut)])
        nxt = self._next_contact(path, tc, zc, u + e * v_rel) if CARRY and U_in is not None else None
        for scale, carry, name in FITS:
            if carry and nxt is None:
                continue
            m = now_n + scale * (n - now_n)
            U_out = None if U_in is None else U_in + (1 + e) * v_rel * (m + self.theta) / (1 + k)  # (the true normal)
            new = [path_until(p, cut).to(tc, (g, 0, 0)).cruise(tc + HOLD) for p, g in zip(old, (m[0], m[1], float(m @ c)))]
            end = tc + HOLD
            if carry and nxt is not None and U_out is not None:
                t2, v2 = nxt
                n2 = _within(-(1 + k) * U_out / ((1 + e) * v2) - self.theta)
                v_out = v_l + (1 + e) * v_rel * (m + self.theta)  # where the touch law sends the ball (frictionless)
                c2 = p_c + v_out * (t2 - tc) - plate(t2)
                new = [p.to(t2, (g, 0, 0)).cruise(t2 + HOLD) for p, g in zip(new, (n2[0], n2[1], float(n2 @ c2)))]
                end = t2 + HOLD
            new = tuple(p.to(end + RAMP, (0, 0, 0)) for p in new)
            if self._rates_ok(new, cut, end + RAMP, path):
                self.tilt = new
                self.last = (phase, v_l, m, v_rel, U_out, U_in)
                self.aim = (tc, end - HOLD, early)
                self._count("steer_fit", name)
                if carry:
                    self._count("steer_carries")
                if early:
                    self._count("steer_early_aims")
                return
        self._count("steer_fit", "none")
        if self.tilt is not None and max(p.t for p in self.tilt) > cut:  # none fits: not the last aim (its contact's),
            self._level(cut, path)  # level from here

    def _next_contact(self, path: Path, tc: float, zc: float, up: float) -> tuple[float, float] | None:
        """(t, closing speed) of the contact after the one at tc (the ball's bottom at zc, leaving at `up` mm/s) on the
        heave in force, if it is one to steer: soon enough that the next flight's own aim may come too late (CARRY_T),
        far enough for a segment between the two holds (CARRY_SEG), and not a dock (MIN_V); None otherwise."""
        t, zb, vb = flight(zc, up, self.ball, tc)
        t2 = meets(path, t, zb, tc + HOLD)
        if t2 is None or t2 - tc > CARRY_T or t2 - tc - HOLD < CARRY_SEG:
            return None
        v2 = path.at(t2, 1) - float(np.interp(t2, t, vb))
        return (t2, v2) if v2 >= MIN_V else None
