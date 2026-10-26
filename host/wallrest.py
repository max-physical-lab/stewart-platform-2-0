"""The rally filter's rest state (host/wallflight.py WallFlight, `rest_on`; docs/rally.md §4.11): a serve's ball is at rest
until its frames say otherwise.

A ball held in a hand is not the filter's model: gravity pulls the estimate down a little every frame, the frames pull
it back, and it settles at v_z ≈ −1300 mm/s, 60 mm low — and the planner, which asks only n ≥ n_min and σ_vz ≤ 150, planned
the serve's strike on it, and again on the first frames after the release, which the wrong velocity still colours.

So a serve's first sighting (no spin known, no bounce, no wall: the tilt learner's `serve`) starts the filter in REST:
no propagation, v pinned at 0, the position the weighted mean of the last WINDOW frames, the frames kept (BUF). The
planner is told (`at()`: "rest") and plans nothing from it (host/returner.py `_plan`). Two ways out:
- the fall (host/fallonset.py: the statistic of host/tiltlearn.py — the vertical as flat, then ½G·τ² from a frame j —
  with REST_N frames after it): the filter restarts at frame j on the rest's mean with v = 0 ± REST_V and the
  frames after j are applied to it in order (a replay: ~REST_N … 20 propagations once);
- the frames leave the gate of one point (χ² of the last WINDOW frames about their weighted mean, 3 dof each, past
  its 5σ point × MARGIN): a ball found moving, or moved; the filter restarts at the change point of "still, then moving"
  (host/restfit.py: a ball seen already falling restarts on its first frame, a hand's slide or a toss on its own onset
  — not on the stationary frames before it, which flown through the model's gravity read a slide at 300 mm/s as
  v_z ≈ −1300 mm/s with σ_vz 70, the planner's gate passed) with v = 0 ± the spec's v0, and the frames after it are replayed.
Both exits wait for the noise learner's first estimate (host/wallearn.py: 4 samples, frame 8) and restart and replay on the noise as
far as it is known then, not on the host's guess (3–6× too small at 2 px) the frames were first weighed with.
A restart after either is the filter of host/flight.py from there on. The state never comes back (a flight rests only
at its start). It is not kept with the late-observation log (`keep`: the rally has none): off when there is one.

A noise in z of ~15 mm per frame (the diameter's, along the ray) cannot tell a ball let go from one held in fewer than
~12 frames: the planner waits for the fall, where it used to plan on the first 8 frames — a serve falls for ~0.35 s.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from .camtilt import G_MM
from .fallonset import fall_onset
from .restfit import motion_onset

REST_N = 8  # frames after the onset the statistic needs (host/fallonset.py)
EXIT_NEEDS_NOISE = True  # (experiment switches: docs/rally.md §4.12)
HONEST_REPLAY = True
REST_CHI2 = 30.0  # the fall's Δχ² to leave the rest by it (host/fallonset.py's, on the frames' own noise: docs/rally.md §4.12)
WINDOW = 24  # frames the rest's mean and gate use (0.2 s at 120 fps)
BUF = 64  # frames kept: the onset is searched in them (a fall is found ~12 frames after it began)
REST_V = 300.0  # mm/s: σ of the velocity a fall starts with (a dropped ball 0; a hand's opening a little)
UNLEARNED = 4.0  # × a frame's covariance until the filter has measured its own noise (host/wallearn.py Noise: the host's
# assumed 0.6 px was 0.3–3× the cameras drawn, docs/rally.md §4.7): seed 2004's 0.96 px read χ²/dof 2.5 against the gate
# at once. The scaled covariance is what the frames are kept with, so the learner turning ready changes only the new ones.
Z_GATE = 5.0  # σ of the gate: a hold of 3 s is ~360 overlapping windows, 99.9 % each (3.1σ) left it by chance (seed 2004, frame 64)
MARGIN = 1.25  # ×: the learned noise is a median of 4th differences, good to ~10 % in σ
ERRORS = (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError)


def gate(dof: int, z: float = Z_GATE) -> float:
    """χ²'s z-σ point at `dof` (Wilson–Hilferty, good to a few % from 3 dof up at 3σ), times MARGIN."""
    c = 2.0 / (9.0 * dof)
    return MARGIN * dof * (1.0 - c + z * c ** 0.5) ** 3


class Rest:
    """WallFlight's rest state (module doc)."""

    rest_on = False  # the state may begin (host/rallier.py RallySpec.rest)
    rest = False  # the filter is in it now
    noise: Any
    rest_stats: dict[str, int]  # begun, left by a fall, left by the gate, left by an error (the bench reports them)
    x: np.ndarray | None
    P: np.ndarray
    t: float
    n: int
    seen: float
    n_flight: int
    over: int
    bounces: int
    landed: bool
    walls: int
    spin_known: bool
    spec: Any
    faults: Any
    _log: Any
    _cand: Any
    _rk: int  # frames kept
    _rstamp: tuple | None  # the noise (σ_px, σ_d, scale) the frames kept are weighed with

    if TYPE_CHECKING:
        def reset(self) -> None: ...

        def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None: ...

    def _rest_clear(self) -> None:
        self.rest, self._rk = False, 0

    def _rest_ok(self) -> bool:
        """Any restart of the flight begins it, if allowed: the serve's first sighting, but also a ball found again after the
        filter forgot it (unseen past `lost`) — a rally's, mid-air: its frames leave the gate within a few frames and the filter
        restarts on the first of them (a change point at the window's start) — and no late-observation log. (The spin hint
        is not consulted: a strike's reseed is not a restart, `reseed` clears the state.)"""
        return self.rest_on and self._log is None

    def _rest_begin(self, t: float, z: np.ndarray, Rm: np.ndarray) -> bool:
        """The first sighting's rest; False (the filter takes the frame as any first one, traced) where its covariance cannot be
        inverted."""
        if self.x is not None:
            self.reset()  # (forgotten: start over at this sighting, as Flight does)
        if getattr(self, "_rt", None) is None:
            self._rt, self._rz = np.empty(BUF), np.empty((BUF, 3))
            self._rA, self._rB = np.empty((BUF, 3, 3)), np.empty((BUF, 3, 3))
            self._rR, self._rI, self._rs = np.empty((BUF, 3, 3)), np.empty((BUF, 3, 3)), np.empty(BUF)
            self.rest_stats = {"begin": 0, "fall": 0, "moved": 0, "fault": 0}
        self.rest, self._rk, self._rstamp = True, 0, None
        self.n, self.n_flight, self.t, self.seen = 1, 1, t, t
        try:
            self._rest_take(t, z, Rm)
            self._rest_set(*self._rest_mean()[:2])
        except ERRORS as e:
            self.faults.append((t, f"rest: {type(e).__name__}: {e}"))
            self.rest_stats["fault"] += 1
            self.rest, self._rk = False, 0
            return False
        self.rest_stats["begin"] += 1
        return True

    def _rest_noise(self) -> tuple[float, float, float]:
        """(σ_px, σ_d, scale) the frames are weighed with in the rest's own statistics (the mean, the gate, the fall's): the
        learned noise once it has its full window (`Noise.full`) at scale 1, until then the host's guess (FlightSpec px,
        d_px) × UNLEARNED — the exits are as sensitive as they have been, whatever the camera. (The filter after them is
        weighed on what is known: `_rest_honest`.)"""
        nz = self.noise
        if nz is not None and nz.full:
            return nz.px, nz.d_px, 1.0
        return self.spec.px, self.spec.d_px, UNLEARNED

    def _rest_honest(self, a: int, b: int) -> np.ndarray:
        """The frames a..b−1's covariances on the noise as far as it is known now (the learned estimate from its 4th sample on,
        shrunk toward the guess: host/wallearn.py `Noise`), at scale 1: what the filter restarts and replays them with."""
        nz = self.noise
        sp, sd = (nz.px, nz.d_px) if nz is not None and nz.ready else (self.spec.px, self.spec.d_px)
        return sp * sp * self._rA[a:b] + sd * sd * self._rB[a:b]

    def _rest_take(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        """A frame kept with the parts of its covariance (R = σ_px²·A + σ_d²·B): the frames kept are re-weighed whenever the noise
        learned moves, so the fall is looked for, and the filter restarted, on what the camera's noise has since turned out to be."""
        if self._rk >= BUF:
            for a in (self._rt, self._rz, self._rA, self._rB, self._rR, self._rI, self._rs):
                a[:-1] = a[1:]
            self._rk -= 1
        k, parts = self._rk, getattr(self, "_parts", None)
        sp, sd, c = stamp = self._rest_noise()
        if parts is None:  # (a frame no `_measure` made: its covariance as given, whatever the noise)
            parts = (Rm / (sp * sp), np.zeros((3, 3)))
        self._rt[k], self._rz[k], self._rA[k], self._rB[k] = t, z, parts[0], parts[1]
        if stamp != getattr(self, "_rstamp", None):
            m = k + 1
            self._rR[:m] = sp * sp * self._rA[:m] + sd * sd * self._rB[:m]
            self._rs[:m] = c
            self._rI[:m] = np.linalg.inv(self._rR[:m]) / c
            self._rstamp = stamp
        else:
            self._rR[k] = sp * sp * self._rA[k] + sd * sd * self._rB[k]
            self._rs[k] = c
            self._rI[k] = np.linalg.inv(self._rR[k]) / c
        self._rk = k + 1

    def _rest_mean(self, b: int | None = None) -> tuple[np.ndarray, np.ndarray, float, int]:
        """The weighted mean of the frames a..b (the last WINDOW up to b, default the latest), its covariance, the χ² of
        the frames about it and its dof (the frames' covariances as weighed now: `_rest_noise`)."""
        b = self._rk if b is None else b
        a = max(0, b - WINDOW)
        Ri, zs = self._rI[a:b], self._rz[a:b]
        P = np.linalg.inv(Ri.sum(0))
        mu = P @ np.einsum("nij,nj->i", Ri, zs)
        e = zs - mu
        return mu, P, float(np.einsum("ni,nij,nj->", e, Ri, e)), 3 * (b - a - 1)

    def _rest_set(self, mu: np.ndarray, P: np.ndarray) -> None:
        self.x = np.concatenate([mu, np.zeros(3)])
        self.P = np.zeros((6, 6))
        self.P[:3, :3], self.P[3:, 3:] = P, 25.0 * np.eye(3)

    def _rest_frame(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        """A frame while at rest: kept; the rest's mean, or the way out."""
        self.t, self.seen, self.n, self.n_flight = t, t, self.n + 1, self.n_flight + 1
        try:
            self._rest_take(t, z, Rm)
            mu, P, chi2, dof = self._rest_mean()
            if EXIT_NEEDS_NOISE and self.noise is not None and not self.noise.ready:
                self._rest_set(mu, P)  # (no noise estimate yet — the first 8 frames: no scale to tell a fall or a move by, 2 px read a gate at 3 frames)
                return
            k = self._rk
            j = None
            if k > REST_N:
                j = fall_onset(self._rt[:k], self._rz[:k, 2], self._rR[:k, 2, 2] * self._rs[:k], REST_N, REST_CHI2)
            moved = dof > 0 and chi2 > gate(dof)
        except ERRORS as e:  # (a covariance the frames could not invert: the filter takes over, traced)
            self.faults.append((t, f"rest: {type(e).__name__}: {e}"))
            self.rest_stats["fault"] += 1
            self._rest_leave(None)
            return
        if j is None and not moved:
            self._rest_set(mu, P)
            return
        self._rest_leave(j)

    def _rest_leave(self, j: int | None) -> None:
        """The way out: the filter restarted at frame s on the noise as it is known (`_rest_honest`) — a fall's onset j (the
        rest's mean, v = 0 ± REST_V) or the gate's change point (`restfit.motion_onset`: that frame, v = 0 ± v0) — and the
        frames after it applied in order."""
        k = self._rk
        Rh = self._rest_honest(0, k) if HONEST_REPLAY else self._rR[:k].copy()
        if j is None:
            a = max(0, k - WINDOW)
            try:
                s = a + motion_onset(self._rt[a:k], self._rz[a:k], Rh[a:k], G_MM)
            except ERRORS as e:  # (a covariance that would not invert: the window's oldest, traced)
                self.faults.append((float(self._rt[k - 1]), f"rest: {type(e).__name__}: {e}"))
                s = a
            mu, P, v0 = self._rz[s].copy(), Rh[s].copy(), self.spec.v0
            self.rest_stats["moved"] += 1
        else:
            s, v0 = j, REST_V
            i0 = max(0, j + 1 - WINDOW)
            Ih = np.linalg.inv(Rh[i0:j + 1])
            P = np.linalg.inv(Ih.sum(0))
            mu = P @ np.einsum("nij,nj->i", Ih, self._rz[i0:j + 1])
            self.rest_stats["fall"] += 1
        self.rest = False
        self.x = np.concatenate([mu, np.zeros(3)])
        self.P = np.zeros((6, 6))
        self.P[:3, :3], self.P[3:, 3:] = P, v0 ** 2 * np.eye(3)
        self.t = self.seen = float(self._rt[s])
        self.n = self.n_flight = 1
        self.landed, self.bounces, self._cand, self.over = False, 0, None, 0
        for i in range(s + 1, k):
            self._apply_point(float(self._rt[i]), self._rz[i].copy(), Rh[i].copy())

    def _rest_at(self, t: float) -> dict:
        """`at` while at rest: where it is, v = 0; `rest` tells the planner not to plan on it."""
        assert self.x is not None
        return {"ok": True, "t": t, "pos": self.x[:3].copy(), "vel": np.zeros(3), "sigma_z": float(np.sqrt(self.P[2, 2])),
                "sigma_vz": 0.0, "landed": False, "bounces": 0, "n": self.n, "seen": self.seen, "rest": True}

    def _rest_turn(self, e: np.ndarray, Rd: np.ndarray) -> None:
        """The mount's tilt moved (host/wallflight.py set_tilt: about the eye e by Rd): the frames kept go with it."""
        k = getattr(self, "_rk", 0)
        if self.rest and k:
            self._rz[:k] = e + (self._rz[:k] - e) @ Rd.T
            for a in (self._rA, self._rB, self._rR, self._rI):
                a[:k] = Rd @ a[:k] @ Rd.T
