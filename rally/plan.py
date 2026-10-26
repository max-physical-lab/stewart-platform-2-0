"""The wall rally's planner: Return's (returning/plan.py), the ball sent off the wall back onto the plate's center.

Deadbeat on the next contact: every strike is planned from the incoming ball's estimate so that the ball, off the
wall, comes back down through the nominal contact (rally/orbit.py Setup.contact) — not to a fixed point on the wall
(that one leaves the contact's lateral error × −1/e_w hit to hit: unstable, rally/returnmap.py). The wall's aim
point then moves with the contact (≈ 0.57 of its offset), its height with the flight time.

Return's planner with its flight hooks through the wall (rally/nbwall.py, rally/solve.py): the incoming flight
(`incoming`: an estimate from before the wall comes back off it), the screen and the exact launch (contact ->
wall -> contact), σ_L the next contact's error (rally/solve.py sigma). The flight times screened are the nominal
orbit's ± SPAN (`tfs`): each keeps the wall's height near H (a long tf goes higher). Everything else — candidates,
the sheets, rates, accelerations, the plate off the ball, the binding — is Return's.
"""

from __future__ import annotations

import numpy as np

from balance.ball import Ball
from returning.plan import DT_C, HORIZON, Planner
from returning.plan import LIMITS
from returning.solve import SIGMAS, Sigmas
from returning.strike import Law

from . import nbwall, solve
from .orbit import Setup, orbit

SPAN, NT = 0.12, 7  # the flight times: the nominal's × (1 ± SPAN), NT of them
TF_COST = 200.0  # mm of σ_L per s of tf off the nominal, in the ranking: σ_L ∝ tf would lower the orbit every hit
SAT_A, SAT_U, SAT_R = -2.31, 2.81, 1.85  # log(sat_ms + 0.5) ≈ A + U·u (m/s) + R·rate usage: R² 0.72. Fitted on the 2 px arm
# (1980 hits of bench_px2_main_a.json) for ONE drive model and J0: refit per machine — `uv run python -m rally.hitstats --fit
# <bench jsons>` reproduces these three from that file (a, b, c together: −2.28, 2.68, 1.91)
SAT_FREE, SAT_COST, SAT_MS = 4.0, 100.0, 20.0  # ms of expected saturation that costs nothing; mm per SAT_MS past it; the gate


class RallyPlanner(Planner):
    def __init__(self, ball: Ball, law: Law, setup: Setup, center, top: float, radius: float,
                 wait: tuple[float, float, float] = (0.0, 0.0, 0.0), sig: Sigmas = SIGMAS, ew: float = solve.SIGMA_EW):
        super().__init__(ball, law, np.zeros(3), center, top, radius, wait, sig)
        self.setup, self.ew = setup, ew
        self.sat_cost, self.sat_free = SAT_COST, SAT_FREE  # (the host's RallySpec.sat_cost, .sat_free)
        top0 = self.z_b + top
        self.T = setup.contact(center, top0, ball)
        self.W = nbwall.wall_params(setup.wall, center, ball)
        self.nominal = orbit(setup, ball, law, center, top0)
        self.track = self.nominal.pop("track")  # (1 ms, m: rally/screen.py's; not pickled, catching/offtick.py)
        self.tfs = self.nominal["tf"] * (1 + np.linspace(-SPAN, SPAN, NT))
        self.spin = np.zeros(3)  # rad/s, world: the incoming estimate's spin (the host's: host/rallier.py)
        self._w = np.zeros((1, 3))

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "track"}

    def set_wall(self, e: float) -> None:
        """The wall's restitution the host believes (learned online: host/rallier.py)."""
        self.W = self.W.copy()
        self.W[nbwall.EW] = e

    def set_face(self, d: float) -> None:
        """The wall's face {n·p = d} (m) the host believes (learned online: host/rallier.py)."""
        self.W = self.W.copy()
        self.W[nbwall.D] = d

    def incoming(self, t_e: float, p, v) -> tuple[np.ndarray, np.ndarray]:
        """Return's, through the wall, the ball spinning at `spin` (the host's: its strike's spin out, through the wall
        if the estimate is past it; its Magnus in, its spin at every sample kept for the strike: `_spin_in`)."""
        n = int(HORIZON / DT_C)
        x = nbwall.track(np.asarray(p, float) * 1e-3, np.asarray(v, float) * 1e-3, np.asarray(self.spin, float), self.cd,
                         self.cl, DT_C, n, self.W)
        self._w = x[:, 6:9]
        return t_e + DT_C * np.arange(n + 1), x[:, :6] * 1e3

    def _spin_in(self, k) -> np.ndarray:
        return self._w[k]

    def _screen(self, C, tfs) -> np.ndarray:
        return solve.screen(C * 1e-3, self.T * 1e-3, tfs, self.ball, self.W)

    def _spread(self, C, vin, a, b, u, v1, tf, win) -> np.ndarray:
        """The ranking's: σ_L + TF_COST·|tf − the nominal's| (the reported σ_L is `_spread1`'s, without it)."""
        return solve.sigma(C * 1e-3, vin, win, a, b, u, v1, tf, self.law, self.ball, self.W,
                           self.sig, self.ew) + TF_COST * np.abs(tf - self.nominal["tf"])

    def sat_ms(self, u, rate) -> np.ndarray:
        """ms: the longest drive saturation a strike at u (mm/s) with crank-rate usage `rate` is expected to cause
        (the fit of log(sat + 0.5) on u and rate over 1980 hits of the 2 px arm, docs/rally.md §4.10: a geometric mean, exp of
        the mean of the log, below the arithmetic mean; the tail is ~3× it: 22.1 ms seen against 5.5 expected)."""
        return np.exp(SAT_A + SAT_U * np.abs(u) * 1e-3 + SAT_R * np.minimum(rate, 1.5)) - 0.5

    def _risk(self, u, R) -> np.ndarray:
        """mm: SAT_COST per SAT_MS of expected saturation past SAT_FREE (the ranking would take a strike at 96 % of the
        crank-rate and acceleration limits for 4.6 mm of σ_L; the drives saturate 22 ms there, the gate is 20)."""
        return self.sat_cost * np.maximum(self.sat_ms(u, R[..., LIMITS.index("rate")]) - self.sat_free, 0.0) / SAT_MS

    def _exact(self, C, tf, Vin, Win) -> tuple[dict, np.ndarray, np.ndarray]:
        return solve.exact(C[None] * 1e-3, self.T * 1e-3, np.array([tf]), Vin[None] * 1e-3, Win[None],
                           self.ball, self.law, self.W)

    def _spread1(self, C, Vin, a, b, u, v1, w1, tf, Win) -> float:
        return float(solve.sigma(C * 1e-3, Vin * 1e-3, Win, a, b, u * 1e-3, v1[0], tf, self.law, self.ball,
                                 self.W, self.sig, self.ew))


DRIBBLE_TFS = np.array([0.35, 0.45, 0.55])  # s: straight up and back down onto the plate's center


class Dribble(RallyPlanner):
    """The rally's recovery (host/rallier.py fallback): a soft hit straight up, back down onto the contact — no wall
    (Return's own outgoing flight), the incoming still through it (an estimate from before the wall)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.tfs = DRIBBLE_TFS

    def _screen(self, C, tfs) -> np.ndarray:
        return Planner._screen(self, C, tfs)

    def _spread(self, C, vin, a, b, u, v1, tf, win) -> np.ndarray:
        return Planner._spread(self, C, vin, a, b, u, v1, tf, win)

    def _exact(self, C, tf, Vin, Win) -> tuple[dict, np.ndarray, np.ndarray]:
        return Planner._exact(self, C, tf, Vin, Win)

    def _spread1(self, C, Vin, a, b, u, v1, w1, tf, Win) -> float:
        return Planner._spread1(self, C, Vin, a, b, u, v1, w1, tf, Win)

    def _risk(self, u, R) -> float:
        return 0.0  # (a soft hit up: nothing to save)
