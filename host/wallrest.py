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
  (host/restfit.py: a ball seen already falling restarts on the window's first frame as any first sighting, a hand's slide or a
  toss on its own onset — not on the stationary frames before it, which flown through the model's gravity read a slide at
  300 mm/s as v_z ≈ −1300 mm/s with σ_vz 70, the planner's gate passed) with v = 0 ± the spec's v0, and the frames after it are replayed.
A restart after either is the filter of host/flight.py from there on. The state never comes back (a flight rests only
at its start). It is not kept with the late-observation log (`keep`: the rally has none): off when there is one.

A noise in z of ~15 mm per frame (the diameter's, along the ray) cannot tell a ball let go from one held in fewer than
~12 frames: the planner waits for the fall, where it used to plan on the first 8 frames — a serve falls for ~0.35 s.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from . import camtilt
from .camtilt import G_MM
from .fallonset import ONSET_CHI2, fall_onset
from .restfit import motion_onset

REST_N = 8  # frames after the onset the statistic needs (host/fallonset.py)
WINDOW = 24  # frames the rest's mean and gate use (0.2 s at 120 fps)
BUF = 64  # frames kept: the onset is searched in them (a fall is found ~12 frames after it began)
REST_V = 50.0  # mm/s: σ of the velocity a fall starts with (a dropped ball 0; a hand's opening a little; main's 300 left the
# serve's σ_vz past the planner's 150 for ~6 frames more: docs/rally.md §4.13)
UNLEARNED = 4.0  # × a frame's covariance until the filter has measured its own noise (host/wallearn.py Noise: the host's
# assumed 0.6 px was 0.3–3× the cameras drawn, docs/rally.md §4.7): seed 2004's 0.96 px read χ²/dof 2.5 against the gate
# at once. The scaled covariance is what the frames are kept with, so the learner turning ready changes only the new ones.
EARLY_SCALE = 1.5  # × a frame's covariance while the noise is the early estimate (3rd differences, ±25 % in σ at ~10 frames), not the guess
Z_GATE = 5.0  # σ of the gate: a hold of 3 s is ~360 overlapping windows, 99.9 % each (3.1σ) left it by chance (seed 2004, frame 64)
EARLY_CHI2 = 5.0  # the Δχ² a fall that began at the first sighting must win (EARLY_J frames of onset searched): a serve dropped as it is first
# seen is that, not a ball held for a while, and the ONSET_CHI2 of a search over every onset (30: ~19 frames at 2 px) comes after the
# plan's last chance (docs/rally.md §4.13); 0: off
EARLY_J = 3
MARGIN = 1.25  # ×: the learned noise is a median of 4th differences, good to ~10 % in σ
ERRORS = (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError)


def gate(dof: int, z: float = Z_GATE) -> float:
    """χ²'s z-σ point at `dof` (Wilson–Hilferty, good to a few % from 3 dof up at 3σ), times MARGIN."""
    c = 2.0 / (9.0 * dof)
    return MARGIN * dof * (1.0 - c + z * c ** 0.5) ** 3


class Rest:
    """WallFlight's rest state (module doc)."""

    rest_on = False  # the state may begin (host/rallier.py RallySpec.rest)
    rest_early = EARLY_CHI2  # RallySpec.rest_early
    rest_v = REST_V  # RallySpec.rest_v
    rest_onset = ONSET_CHI2  # RallySpec.rest_onset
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
    tilt: np.ndarray
    _rA: np.ndarray
    _rB: np.ndarray
    _rcal = False  # the kept frames re-made with the early noise

    if TYPE_CHECKING:
        def reset(self) -> None: ...

        def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None: ...

    def _rest_clear(self) -> None:
        self.rest, self._rk, self._rcal = False, 0, False

    def _rest_ok(self) -> bool:
        """Any restart of the flight begins it, if allowed: the serve's first sighting, but also a ball found again after the
        filter forgot it (unseen past `lost`) — a rally's, mid-air: its frames leave the gate within a few frames and the filter
        restarts on the change point (the window's first frame) — and no late-observation log. (A strike's reseed is not a
        restart: it clears the state.)"""
        return self.rest_on and self._log is None

    def _rest_begin(self, t: float, z: np.ndarray, Rm: np.ndarray) -> bool:
        """The first sighting's rest; False (the filter takes the frame as any first one, traced) where its covariance cannot be
        inverted — it would leave the rest on with no state."""
        if self.x is not None:
            self.reset()  # (forgotten: start over at this sighting, as Flight does)
        if getattr(self, "_rt", None) is None:
            self._rt, self._rz = np.empty(BUF), np.empty((BUF, 3))
            self._rR, self._rI, self._rs = np.empty((BUF, 3, 3)), np.empty((BUF, 3, 3)), np.empty(BUF)
            self._rA, self._rB = np.full((BUF, 3, 3), np.nan), np.full((BUF, 3, 3), np.nan)  # R = σ_px²·A + σ_d²·B (host/wallflight.py _measure)
            self.rest_stats = {"begin": 0, "fall": 0, "moved": 0, "fault": 0}
        self.rest, self._rk, self._rcal = True, 0, False
        self.n, self.n_flight, self.t, self.seen = 1, 1, t, t
        try:
            self._rest_take(t, z, Rm)
            self._rest_set(*self._rest_mean()[:2])
        except ERRORS as e:
            self.faults.append((t, f"rest: {type(e).__name__}: {e}"))
            self.rest, self._rk = False, 0
            self.rest_stats["fault"] += 1
            return False
        self.rest_stats["begin"] += 1
        return True

    def _rest_scale(self) -> float:
        """1 once the frame noise is learned (both its pixel and diameter parts), else UNLEARNED."""
        nz = self.noise
        if nz is not None and len(nz.s_d) >= nz.n_min and nz.ready:
            return 1.0
        return EARLY_SCALE if nz is not None and nz.early_ok else UNLEARNED

    def _rest_known(self) -> bool:
        """The gate runs on a noise that is known (learned, or the early estimate, `noise_early`): a gate on the guess false-leaves
        the rest of a ball held at 2 px within ~6 frames (§4.12), and the way out by the fall (`fall_onset`) stays."""
        nz = self.noise
        return nz is None or not nz.early or nz.early_ok or nz.ready

    def _rest_take(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        if self._rk >= BUF:
            for a in (self._rt, self._rz, self._rR, self._rI, self._rs, self._rA, self._rB):
                a[:-1] = a[1:]
            self._rk -= 1
        k, c = self._rk, self._rest_scale()
        self._rt[k], self._rz[k], self._rR[k], self._rs[k], self._rI[k] = t, z, Rm, c, np.linalg.inv(Rm) / c
        raw = getattr(self, "_raw", None)
        self._rA[k], self._rB[k] = (np.nan, np.nan) if raw is None else (raw[1], raw[2])
        self._rk = k + 1

    def _rest_recal(self) -> None:
        """The noise now known (the early estimate stands: `noise_early`), the frames kept before it re-made with it — their
        covariances were the guess's (UNLEARNED ×), the 0.6 px at a 2 px camera, and a gate on them false-leaves (§4.13)."""
        k = self._rk
        sp, sd = self.noise.for_frame(True)
        Rt = camtilt.rot(-self.tilt) if self.tilt.any() else np.eye(3)
        for i in range(k):
            if np.isnan(self._rA[i, 0, 0]):
                continue
            Rm = Rt @ (sp * sp * self._rA[i] + sd * sd * self._rB[i]) @ Rt.T
            self._rR[i], self._rs[i] = Rm, EARLY_SCALE
            self._rI[i] = np.linalg.inv(Rm) / EARLY_SCALE

    def _rest_mean(self, b: int | None = None) -> tuple[np.ndarray, np.ndarray, float, int]:
        """The weighted mean of the frames a..b (the last WINDOW up to b, default the latest), its covariance, the χ² of
        the frames about it and its dof (the frames' covariances as kept: scaled by `_rest_scale` when they came)."""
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
            if not self._rcal and self.noise is not None and self.noise.early and self.noise.early_ok and not self.noise.ready:
                self._rest_recal()
                self._rcal = True
            mu, P, chi2, dof = self._rest_mean()
            k = self._rk
            j = None
            if k > REST_N:
                v = self._rR[:k, 2, 2] * self._rs[:k]
                j = fall_onset(self._rt[:k], self._rz[:k, 2], v, REST_N, self.rest_onset)
                # (the fall from the first sighting: only on a noise that is known — on the host's guess a ball held at 1 px false-left
                # in 11 of 40 holds within 15 frames, 1 of 40 on the learned noise: docs/rally.md §4.13)
                if j is None and self.rest_early and self.n <= BUF and self._rest_scale() != UNLEARNED:
                    j = fall_onset(self._rt[:k], self._rz[:k, 2], v, REST_N, self.rest_early, EARLY_J)
            moved = dof > 0 and chi2 > gate(dof) and self._rest_known()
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
        """The way out: the filter restarted at frame s — a fall's onset j (the rest's mean, v = 0 ± REST_V) or the gate's
        change point (`restfit.motion_onset`: that frame, v = 0 ± v0) — and the frames after it applied in order."""
        k = self._rk
        if j is None:
            a = max(0, k - WINDOW)
            try:  # (the frames' covariances as weighed: the change point on what the rest's own statistics saw)
                s = a + motion_onset(self._rt[a:k], self._rz[a:k], self._rR[a:k] * self._rs[a:k, None, None], G_MM)
            except ERRORS as e:
                self.faults.append((float(self._rt[k - 1]), f"rest: {type(e).__name__}: {e}"))
                s = a
            mu, P, v0 = self._rz[s].copy(), self._rR[s].copy(), self.spec.v0
            self.rest_stats["moved"] += 1
        else:
            s = j
            mu, P = self._rest_mean(j + 1)[:2]
            v0 = self.rest_v
            self.rest_stats["fall"] += 1
        self.rest = False
        self.x = np.concatenate([mu, np.zeros(3)])
        self.P = np.zeros((6, 6))
        self.P[:3, :3], self.P[3:, 3:] = P, v0 ** 2 * np.eye(3)
        self.t = self.seen = float(self._rt[s])
        self.n = self.n_flight = 1
        self.landed, self.bounces, self._cand, self.over = False, 0, None, 0
        for i in range(s + 1, k):
            self._apply_point(float(self._rt[i]), self._rz[i].copy(), self._rR[i].copy())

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
            self._rR[:k] = Rd @ self._rR[:k] @ Rd.T
            self._rI[:k] = Rd @ self._rI[:k] @ Rd.T
