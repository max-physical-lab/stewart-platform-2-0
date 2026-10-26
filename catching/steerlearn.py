"""What catching/steer.py reads off the flights: the ball's rolling speed U and the plate's level error θ.

- U = (v + k·ωr)/(1+k), the speed the ball rolls at once its slip is gone. No camera sees the spin, but U is known on the
  flight from the release (no spin: v/(1+k)), friction never changes it, and a touch's normal impulse on a normal
  leaning n changes it by (1+e)·v_rel·n/(1+k) (impact.mirror's law: tests/test_steer_aim.py). So the host carries U
  from the release through its aims (each aim's U_out); an unaimed touch keeps it (its plate leans by the level error
  alone: (1+e)·v_rel·θ, ~11 mm/s at 0.09° and 4 m/s). A flight it cannot trace to the release (a ball forgotten and seen
  again after a touch) has U unknown, not spinless: no U-null, no carry, no θ reading. Each aim queues the U after
  each touch it aims (`u_after`: its own, and a carried one's: U_out2 from n2), applied once the flight after that
  touch is seen; a tilt leveled before an aimed touch drops that touch's update (an unaimed touch keeps U), one leveled
  while easing through it leaves U unknown after it (the touch met a tilt no plan holds).
- θ: after a steered touch, read off the next flight once that is seen as well as Catch needs to plan it (n_min
  frames, σ_vz): θ ← θ + GAIN·(Δv_l/((1+e)·v_rel) − n_cmd − θ), across the slip only. The slip at the touch is
  v − ωr = (1+k)/k·(v − U) (along v only when the ball has no spin); friction acts along it, and the plant's tangential
  impulse is not the touch law's (a 2 m drop's took 58 of Routh's 141 mm/s), so along it the reading is friction.
"""

from __future__ import annotations

from typing import Any

import numpy as np

GAIN = 0.7  # of each bounce's reading of the level error
SLIP_MIN = 50.0  # mm/s slip at a touch above which θ learns across it only


class Reading:
    """SteerCatch's U and θ (module doc): its state theta, U, last, learn (catching/steer.py SteerCatch.__init__)."""

    theta: np.ndarray
    U: tuple | None  # (flight resets, from bounce, U or None: unknown)
    u_after: list  # [(touch t, (flight resets, bounce after it), U after it or None)] queued by the aim in force
    aim: tuple | None  # (first contact t, last contact t (the carried one), EARLY)
    last: tuple | None  # (flight phase, v_l, n_cmd, v_rel, U_out, U_in) of the last steered touch
    learn: tuple | None  # the same, its touch behind: θ reads it off the next flight
    flight: Any
    spec: Any
    ball: Any
    stats: dict
    pending: tuple | None
    events: list
    _bounce_n: Any  # catching/steerexact.py

    def _count(self, key: str, sub: str | None = None) -> None:
        """stats[key] + 1 (sub: stats[key][sub]); the stats a worker's plan starts from are bare (catching/offwire.py)."""
        if sub is None:
            self.stats[key] = self.stats.get(key, 0) + 1
        else:
            d = self.stats.setdefault(key, {})
            d[sub] = d.get(sub, 0) + 1

    def _track_u(self, est: dict, now: float) -> None:
        """On the flight from the release (no bounce, no planned touch behind it): U = v/(1+k), as seen now."""
        planned = self.pending[2] if self.pending else self.events
        if est["bounces"] or any(e["t"] <= now for e in planned):
            return
        self.U = (self.flight.resets, 0, np.asarray(est["vel"][:2], float) / (1 + self.ball.k))

    def _advance_u(self, phase: tuple) -> None:
        """U after each queued touch once its flight is seen (another reset: the queue is void)."""
        while self.u_after:
            _, (resets, b), u = self.u_after[0]
            if resets != phase[0]:
                self.u_after = []
            elif phase[1] >= b:
                self.U = (resets, b, u)
                self.u_after = self.u_after[1:]
            else:
                return

    def _unaim(self, cut: float, end: float) -> None:
        """The tilt eased to level from cut, flat by end: the U queued after each aimed touch past cut is dropped (the
        touch comes after the ease: unaimed, U kept) or unknown (it meets the ease: a tilt no plan holds); `last`, the
        first touch's θ reading, goes only when that touch is still ahead (behind: it met the planned tilt)."""
        for i, (t, ph, _) in enumerate(self.u_after):
            if t > cut:
                self.u_after = self.u_after[:i] + ([(t, ph, None)] if t < end else [])
                break
        if self.aim is not None and self.aim[0] > cut:
            self.last = None

    def _u_in(self, phase: tuple) -> np.ndarray | None:
        """U on the flight `phase` (resets, bounces), None: unknown (module doc)."""
        if self.U is not None and self.U[0] == phase[0] and phase[1] >= self.U[1]:
            return self.U[2]
        return None

    def _learn(self, est: dict) -> None:
        """θ from the last steered touch, read off the flight after it once that is seen as well as Catch needs to
        plan it: its first estimates still carry the incoming sideways velocity (the filter's bounce is frictionless),
        and read at once they taught θ ≈ GAIN·n_cmd (59 of 78 lost throws learned > 0.5° against a true ≤ 0.09°)."""
        phase = (self.flight.resets, est["bounces"])
        self._advance_u(phase)
        if self.last and self.last[0] != phase:  # its touch is behind: θ reads it off the flight after it
            self.learn, self.last = self.last, None
        if self.learn is None or est["bounces"] != self.flight.bounces:
            return
        (resets, b), v_l, n_cmd, v_rel, _, U_in = self.learn
        if phase != (resets, b + 1):  # not the flight right after it (another bounce first, a reset): nothing to read
            self.learn = None
            return
        if est["n"] < self.spec.n_min or est["sigma_vz"] > self.spec.sigma_vz:
            return
        self.learn = None
        if U_in is None:  # the slip's direction unknown: along it the reading is friction
            self._count("steer_theta_skipped")
            return
        e, k = self.ball.restitution, self.ball.k
        r = self._bounce_n(est["vel"][:2], v_l, U_in, v_rel, 0.0) - n_cmd - self.theta  # (the plant's touch law with aim_exact: catching/steerexact.py)
        slip = (1 + k) / k * (v_l - U_in)
        s = float(np.linalg.norm(slip))
        if s > SLIP_MIN:
            r -= (r @ slip) * slip / s ** 2
        self.theta += GAIN * r
