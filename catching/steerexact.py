"""SteerCatch's aim arms (docs/catching-frontier.md §4, "aim law"): the touch law the aim plans with, and the shield's cap on the aim.

- `CatchSpec.aim_exact`: the bounce's aim inverts the plant's touch (catching/touch.py strike: Routh–Coulomb on the ball's rolling speed U) instead of
  the frictionless small-angle v_out = v_l + (1+e)·v_rel·n; so do the U and the contact point a touch leaves for the carry. U unknown (a flight not
  traced to the release): the old law.
- `CatchSpec.plan_shield`: the aim's |n| is held to what the tick's shield (catching/shield.py `cap_under`) lets the plate tilt toward n at the
  contact, over the tilt's hold; the plan read g (SLOPE 2°/mm) and the shield clips at 0.359°/mm, so a tilt the table allowed was cut at the touch
  while U_out was booked for the whole.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .steeraim import HOLD
from .touch import bounce_normal, strike

HI_STEP = math.sin(math.radians(8.0))  # the conditional tilt before a lifted TILT_HI (catching/ceiling.py): the ladder's middle step
N_HOLD = 5  # samples of the plate's height over the hold
MARGIN = 0.1  # deg under the shield's cap the aim stays (the cap is continuous: a sample's worth)


class Exact:
    """SteerCatch's `_bounce_n`, `_touch`, `_shield_n` (module doc)."""

    spec: Any
    ball: Any
    _why = "other"  # the try whose plan `_rates_ok` is checking (`_fit`)
    _count: Any
    _rates_ok: Any

    def _bounce_n(self, v_des, v_l, U_in, v_rel: float, u: float) -> np.ndarray:
        """n (true normal, xy) that sends the ball off at v_des from a flight with sideways velocity v_l, rolling speed U_in (None: unknown)."""
        if getattr(self.spec, "aim_exact", False) and U_in is not None:
            return bounce_normal(v_des, v_l, U_in, v_rel, u, self.ball)
        return (np.asarray(v_des, float) - np.asarray(v_l, float)) / ((1 + self.ball.restitution) * v_rel)

    def _touch(self, v_l, U_in, v_rel: float, u: float, n) -> tuple[np.ndarray, np.ndarray | None]:
        """(v_out, U_out) of the touch on true normal n (U_out None: U_in unknown)."""
        if getattr(self.spec, "aim_exact", False) and U_in is not None:
            return strike(v_l, U_in, n, v_rel, u, self.ball)
        e, k = self.ball.restitution, self.ball.k
        dv = (1 + e) * v_rel * np.asarray(n, float)
        return np.asarray(v_l, float) + dv, None if U_in is None else U_in + dv / (1 + k)

    def _shield_n(self, n, xy, heave, tc: float, lift: float = 0.0) -> float:
        """sin of the shield's cap toward n at the contact (the plate at pose x, y `xy`, the least over the hold of `heave` + lift), 1 when not asked or no shield."""
        shield = getattr(self, "_shield", None)
        if not getattr(self.spec, "plan_shield", False) or shield is None or float(np.hypot(*n)) < 1e-9:
            return 1.0
        ts = tc + np.linspace(0.0, HOLD, N_HOLD)
        poses = np.zeros((N_HOLD, 6))
        poses[:, :2] = xy
        poses[:, 2] = [heave.at(float(s)) + lift for s in ts]
        cap = float(shield().cap_dir(poses, math.atan2(n[1], n[0])).min())
        return math.sin(math.radians(max(cap - MARGIN, 0.0)))

    def _ladder(self, n, hi: float, now: float) -> list:
        """`CatchSpec.hi_ladder`: with TILT_HI lifted past 8° and the aim past 8°, the 8° tries (`*_mid`) between the lifted `*_hi` and the 4° ones:
        a 12° tilt too fast for the cranks or the table fell to 4°, not to the 8° it was allowed before."""
        mid = max(HI_STEP, now + 1e-9)
        if not getattr(self.spec, "hi_ladder", False) or mid >= hi - 1e-9 or float(np.hypot(*n)) <= HI_STEP:
            return []
        from .steer import FITS, HI

        return [(mid, np.asarray(n, float) * min(1.0, mid / float(np.hypot(*n))), sc, ca, f"{nm}_mid") for sc, ca, nm in FITS[:2] if HI]

    def _fit(self, new, cut: float, end: float, path, cap: float, name: str) -> bool:
        """`_rates_ok` for the try `name`: its refusals are counted by it (`_refuse`)."""
        self._why = name
        try:
            return self._rates_ok(new, cut, end, path, cap)
        finally:
            self.__dict__.pop("_why", None)  # (the class's "other" again: a worker's state is unchanged by the call)

    def _refuse(self, reason: str) -> bool:
        """False, counted: `steer_refuse[<try>:<check>]` (checks: bound, table, crank, drive)."""
        self._count("steer_refuse", f"{self._why}:{reason}")
        return False
