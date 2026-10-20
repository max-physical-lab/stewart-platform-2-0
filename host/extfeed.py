"""Catch and Return fed by external cameras (balance/exttrack.py), and Catch told its release.

`ExtFeed` is the seam: a mode that mixes it in takes an external view as a ray into its flight filter
(host/flight.py `ray`) and plans on it as it plans on a frame. Host/host.py hands an external View to the
mode's `ext`; the under-plate camera's frames go to `frame` as ever.

- `use_ext(only=False, belief=None)`: switch it on (`belief`: the plate pose the mounted views are read against). The filter keeps `KEEP` s of observations so views and frames that
  reach the host out of exposure order are put back in order (host/flightobs.py). `only`: the filter takes
  the external views alone (Catch.frame, Return.frame skip the flight; the under-plate camera still
  balances a landed ball, and Return's κ learning, which reads its frames, is idle).
- Off (the default), nothing here runs: the modes are bit-for-bit what they were.
- A view arrives `latency` after its exposure; the filter lives at the last exposure and plans from the
  estimate `at(now)` as for a frame (n counts observations: one per view, so `n_min` is views, and σ_vz ≤
  `sigma_vz` the real gate).

`CatchTold` (Catch's base) adds `expect`, as Return has: the release state told, the plan made on the
nominal flight at once.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .flight import Flight

KEEP = 0.12  # s of observations kept to put late ones in order (the under-plate camera is 20 ms late)
EVERY = 0.004  # s: views come 2.8 ms apart (3 cameras at 120 fps), 1.4 ms (240 fps); a plan costs ~1–10 ms
TOLD_P, TOLD_V = 0.5, 2.0  # mm, mm/s: the σ of a release the host is told (exact: a floor for the filter's matrices)


class ExtFeed:
    flight: Flight
    ext_only = False
    ext_every = EVERY  # s between plans on views (the filter takes every view)
    ext_belief: str | None = None  # the plate pose a mounted view is read against (host/host.py pose_at kind; None: the host's own)
    _ext_last = -np.inf

    def use_ext(self, only: bool = False, keep: float = KEEP, belief: str | None = None) -> None:
        self.ext_only, self.ext_belief = only, belief
        self.flight.keep(keep)

    def ext(self, v, host) -> None:
        """An external camera's view reached the host (balance/exttrack.py View)."""
        if v.px is None or not self._ext_ready():
            return
        o, d = v.origin, v.direction
        if v.mounted:  # on the plate: where the host believes the plate was when the view was exposed
            R, x = host.belief(v.pose_t) if self.ext_belief is None else host.belief(v.pose_t, self.ext_belief)
            o, d = x + R @ o, R @ d
        self.flight.ray(v.t, o, d, v.sigma)
        now = max(v.ready, host.t)
        if now - self._ext_last >= self.ext_every - 1e-12:
            self._ext_last = now
            self._ext_done(now)

    def _ext_ready(self) -> bool:
        raise NotImplementedError

    def _ext_done(self, now: float) -> None:
        raise NotImplementedError


class CatchTold(ExtFeed):
    """Catch's base: the external hooks and `expect` (the rest is host/catch.py)."""

    handed: float | None
    approach: tuple | None
    path: object | None
    pending: tuple | None
    low: bool
    r: float
    spec: Any

    def _surface(self, t: float) -> tuple[float, float]:
        raise NotImplementedError

    def _plan(self, now: float) -> None:
        raise NotImplementedError

    def _ext_ready(self) -> bool:
        return self.handed is None and self.path is not None

    def _ext_done(self, now: float) -> None:
        from .catch import HAND_HOP  # noqa: PLC0415 (catch imports this module)

        f = self.flight
        if f.x is not None:
            zs, vs = self._surface(f.t)
            self.low = f.x[2] - self.r - zs + (f.x[5] - vs) ** 2 / (2 * 9810.0) < HAND_HOP
        self._plan(now)

    def expect(self, p, v, t: float, sigma_p: float = TOLD_P, sigma_v: float = TOLD_V, hold: bool = False) -> dict:
        """A release the host is told of (world mm, mm/s, at host time t): the flight filter is the told state
        (σ `sigma_p` mm, `sigma_v` mm/s, `n_min` frames' worth: both gates of `_plan` pass), planned from the nominal
        flight at once, from the plan as it will stand `plan_delay` s on. Later views and frames refine it as
        any plan (and correct the ball's real drag and bounce); `hold`: they do not (the filter is carried to each
        one's time on the nominal flight and stays the told one's: the L3 ceiling, exact release state and nominal
        model, until its first contact). Waiting only (no hand-off, approach or plan
        pending). -> {"t", "planned", "why"}: why a plan was not made (None: it was)."""
        out: dict = {"t": t, "planned": False, "why": None}
        if self.handed is not None or self.approach is not None or self.path is None:
            out["why"] = "not waiting"
        elif self.pending is not None:
            out["why"] = "a plan is pending"
        else:
            self.flight.seed(t, np.asarray(p, float), np.asarray(v, float), sigma_p, sigma_v, self.spec.n_min)
            self.flight.frozen = hold
            self.low = False
            self._plan(t)
            out["planned"] = self.pending is not None
            out["why"] = None if out["planned"] else "refused by the planner (a hop too small, or no feasible plan)"
        return out


class ReturnExt(ExtFeed):
    """Return's base: the external hooks (the rest is host/returner.py)."""

    paths: tuple | None

    def _plan(self, now: float) -> None:
        raise NotImplementedError

    def _ext_ready(self) -> bool:
        return self.paths is not None

    def _ext_done(self, now: float) -> None:
        self._plan(now)
