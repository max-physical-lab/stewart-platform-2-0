"""The rally filter's adaptive prior (host/wallflight.py WallFlight, `adapt`): each frame, before it corrects the
prior (host/flight.py `_prior` hook), the frame weighed at the predicted distance (`_weigh`), a wall bounce the
estimate missed snapped (`_snap`), and a frame far outside the prior's spread grows P (NIS: `_prior`).

A filter with little process noise (its model knows the drag and the lift) trusts its track over ~0.4 s; when that
track is wrong (a reseed on a strike that met the ball a few ms off its plan, a wall bounce the estimate did not cross)
the frames' evidence must take it over within a few frames, not ~0.3 s.

The weigh and the NIS count frames since the prior last restarted on something other than the frames (`n_flight`: a
reseed or a first sighting), not since a bounce: a wall or plate bounce's prior is the frames' own estimate through the
bounce's map, whose error shows in exactly the first frames after it (a bounce taken 41 ms early read NIS 47–239 on
the next 4 frames with the lift off, seed 2033).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from balance.camera import Camera
    from balance.wall import Wall

    from .tiltlearn import Faults
    from .wallearn import Noise

ERRORS = (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError)  # a learner's failure: not had, traced
SNAP_MM, SNAP_SIG = 40.0, 3.0  # mm off the face, σ of the frame back from it: a turn the estimate missed (`_snap`)
NIS_GATE, NIS_MAX, ADAPT_N = 16.3, 10.0, 6  # χ²₃'s 99.9 %; P grown at most this much by one frame; frames since a
# restart before the weigh and the NIS apply (a reseed's first frames' spread is the seed's own)
NIS_FULL = True  # (experiment switch) the NIS only on the noise's full window
NIS_TRUST = 12  # frames since a restart or a bounce past which the prior is trusted over one frame (`_prior`)


class Adapt:
    x: np.ndarray | None
    P: np.ndarray
    n: int
    t: float
    nw: np.ndarray
    wall: Wall | None
    cam: Camera
    noise: Noise | None
    adapt: bool
    inflated: int
    snapped: int
    faults: Faults
    _crossed: tuple | None
    _cand: tuple | None  # a bounce proposed by `_snap`, on trial (frames since, its log-likelihood ratio)
    _cand_t: float
    proposed: int
    n_flight: int
    over: int  # frames in a row past NIS_GATE
    deweighted: int

    if TYPE_CHECKING:
        def _gap(self, x) -> float: ...

        def _fly(self, x, P, t0, t1, bounces, landed, w) -> tuple[np.ndarray, np.ndarray, int, bool]: ...

        def _bounce(self, x, P, move: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]: ...

    def _since(self) -> int:
        """Frames since the prior last restarted on something other than the frames (module doc)."""
        return self.n_flight

    def _prior(self, z: np.ndarray, Rm: np.ndarray) -> np.ndarray:
        """With `adapt`: the frame weighed at the predicted distance (`_weigh`); a wall bounce missed snapped
        (`_snap`); a frame whose normalized innovation ν·S⁻¹·ν (3 dof) is past NIS_GATE for the second frame in a row
        grows the prior's P by its excess (P × NIS/3, ≤ NIS_MAX: Bar-Shalom, Li & Kirubarajan 2001 §11.6, fading memory
        on a detected maneuver). Within NIS_TRUST frames of a restart or a bounce the prior is the suspect (a reseed a
        few ms off, a bounce's map) and the first frame past the gate grows P already; past it, the first one alone has
        its own covariance grown instead (an outlier's weight cut, Huber-like): one frame 4.4σ off along its ray 31
        frames after the wall, its P × 10, put the estimate's v_z 152 mm/s off right before a plan (seed 2007 tick, hit
        274: the plan's v_z +124). Traced (seeds 2007, 2033 tick): past the gate 0.3–1.5 % of frames 4–12 after a
        restart (prior errors: p50 |v| error 250–480 mm/s) against 0.02 % past 12 (χ²'s own 0.1 %)."""
        if not self.adapt or self.x is None:
            self.over = 0
            return Rm
        Rm = self._weigh(z, Rm)
        try:
            self._snap(z, Rm)
        except ERRORS as e:  # (a degenerate covariance in the test: the hypothesis dropped, the frame goes on; traced)
            self._cand = None
            self.faults.append((self.t, f"snap: {type(e).__name__}: {e}"))
        if self._since() < ADAPT_N or not (self.noise is None or (self.noise.full if NIS_FULL else self.noise.ready)):
            self.over = 0
            return Rm  # (a frame noise still the prior's guess reads every frame far off: P would blow up)
        nu = z - self.x[:3]
        try:
            q = float(nu @ np.linalg.solve(self.P[:3, :3] + Rm, nu))
        except ERRORS as e:  # (a degenerate prior: no lift this frame, traced)
            self.faults.append((self.t, f"nis: {e}"))
            self.over = 0
            return Rm
        if q <= NIS_GATE:
            self.over = 0
            return Rm
        self.over += 1
        if self.over == 1 and min(self.n, self._since()) > NIS_TRUST:  # one alone, a settled prior: the frame weighed down
            self.deweighted += 1
            return Rm * min(q / 3.0, NIS_MAX)
        self.P = self.P * min(q / 3.0, NIS_MAX)  # the second in a row: a maneuver
        self.inflated += 1
        return Rm

    def _weigh(self, z: np.ndarray, Rm: np.ndarray) -> np.ndarray:
        """The frame's covariance at the predicted distance D̂, not the one read off its own noisy diameter D: along the
        ray σ ∝ D², across it ∝ D, so a frame whose diameter came out large looked nearer and was weighted up, and
        the many frames a low-noise filter averages pulled its estimate toward the camera (25 mm low mid-flight at
        2 px, seed 2004; Cov(weight, error) ≈ 4D(σ_d/d)²). The covariance (variances) scaled by (D̂/D)² across and
        (D̂/D)⁴ along, once the flight is past its first frames."""
        if self._since() < ADAPT_N:
            return Rm
        assert self.x is not None
        e = self.cam.eye
        D, Dp = float(np.linalg.norm(z - e)), float(np.linalg.norm(self.x[:3] - e))
        d = (z - e) / max(D, 1e-9)
        along = float(d @ Rm @ d)
        lat = Rm - along * np.outer(d, d)
        k = (Dp / max(D, 1e-9)) ** 2
        return k * lat + k * k * along * np.outer(d, d)

    def _snap(self, z: np.ndarray, Rm: np.ndarray) -> None:
        """A bounce the estimate did not cross: its ball still closing on the face within SNAP_MM of it (and at it
        within SNAP_DT at its v_n), and the frame SNAP_SIG σ back on the room's side of it along the normal — the ball
        turned short of the face believed (a face a few mm off, the mount's tilt read off, a track a frame short).
        Without it no crossing is ever registered, so neither the face nor e_w is learned (wallearn) and the face
        stays off: a deadlock (seed 2005, every arm, 3–4 hits).

        One frame 3σ back is also one in ~700 of the noise's own (a frame's along-ray error projects ~0.3 onto the
        normal near the wall): bounced on it at once, the estimate turned 41 ms before the ball did (seed 2033, model,
        hit 290: v_n +591 against the truth's −829, 6 frames of NIS 47–239, the plan's v_z 70 mm/s off) — the open tail
        of docs/rally.md §4.7. So the bounce is a hypothesis (`_cand`: the prior bounced where it stands, updated with
        the frame), carried beside the estimate and decided by the frames that follow: Wald's sequential test on their
        log-likelihood ratio (each frame's Gaussian innovation under both), adopted past +SNAP_LLR, dropped past
        −SNAP_LLR or after SNAP_K frames. The hypothesis turns where the frame says: the estimate's ball moved outward
        along n by |v_n|·dt, dt = n·(z − x)/((1 + e_w)·|v_n|) — the plane it must have turned on, dt before the frame —
        bounced there and flown dt back out (its place along n is the frame's); adopted, the crossing is kept with that time and place
        (wallearn takes it). At 0.83 m/s along the normal the tracks part 14 mm a frame (σ_n ~ 8 mm): a turn shows by
        its 2nd–3rd frame, a noise frame's next ones send it the other way."""
        if self._cand is not None:
            if self._crossed is None:
                self._judge(z, Rm)
                return
            self._cand = None  # (the estimate crossed the face by itself this frame: the hypothesis is moot; adopted it
            # would count the wall twice)
        x, P, n = self.x, self.P, self.nw
        assert x is not None
        vn = float(n @ x[3:])
        if self.wall is None or vn >= 0.0 or self._gap(x) > SNAP_MM:
            return
        if float(n @ (z - x[:3])) <= SNAP_SIG * float(np.sqrt(n @ (P[:3, :3] + Rm) @ n)):
            return
        if self._gap(x) > -vn * SNAP_DT:
            return  # (too slow to be at the face within SNAP_DT: a ball drifting near it, not one that turned there)
        e = float(self.e)  # pyright: ignore[reportAttributeAccessIssue]
        dt = min(float(n @ (z - x[:3])) / ((1.0 + e) * -vn), SNAP_DT)  # (since it turned: the frame's place along n)
        xt = x.copy()
        xt[:3] += -vn * dt * n  # where the estimate's ball met the plane it turned on
        xb, Pb, w = self._bounce(xt, P, move=False)
        xb[:3] += xb[3:] * dt
        xb, Pb = _update(xb, Pb, z, Rm)
        self._cand, self._cand_t = (self.t - dt, xb, Pb, w, x[3:].copy(), xt[:3].copy(), 0.0, 0), self.t
        self.proposed += 1

    def _judge(self, z: np.ndarray, Rm: np.ndarray) -> None:
        """The bounce hypothesis (`_snap`) against the estimate at this frame: adopted, dropped, or carried on."""
        assert self._cand is not None and self.x is not None
        t0, xb, Pb, w, v_pre, x_pre, llr, k = self._cand
        xc, Pc, _, _ = self._fly(xb, Pb, self._cand_t, self.t, 0, False, w)
        llr += _loglik(z, Rm, xc, Pc) - _loglik(z, Rm, self.x, self.P)
        k += 1
        if llr > SNAP_LLR:
            self.x, self.P, self._cand = xc, Pc, None
            self._crossed = (t0, v_pre, w, x_pre)
            self.snapped += 1
        elif llr < -SNAP_LLR or k >= SNAP_K:
            self._cand = None
        else:
            xc, Pc = _update(xc, Pc, z, Rm)
            self._cand, self._cand_t = (t0, xc, Pc, w, v_pre, x_pre, llr, k), self.t


def _update(x, P, z, Rm) -> tuple[np.ndarray, np.ndarray]:
    """The linear KF's update of (x, P) by a point z (covariance Rm) (host/flight.py's)."""
    K = P[:, :3] @ np.linalg.inv(P[:3, :3] + Rm)
    return x + K @ (z - x[:3]), (np.eye(6) - K @ np.eye(6)[:3]) @ P


def _loglik(z, Rm, x, P) -> float:
    """log N(z; x[:3], P[:3, :3] + Rm) (up to the constant)."""
    S = P[:3, :3] + Rm
    nu = z - x[:3]
    return -0.5 * (float(nu @ np.linalg.solve(S, nu)) + float(np.linalg.slogdet(S)[1]))


SNAP_DT = 0.1  # s: a ball farther than this from the face at its v_n did not turn at it (the rally's meets it at ~0.8 m/s)
SNAP_LLR, SNAP_K = 4.0, 4  # the sequential test's bounds (likelihood ratio e⁴ ≈ 55) and its frames at most
