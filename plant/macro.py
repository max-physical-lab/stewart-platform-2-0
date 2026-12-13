"""The multi-rate plant's Python side: plant/multirate.py's arrays, bound to a Stepper, and what
the plant reads of them.

Within a coarse macro MuJoCo's state (d) is the macro's start, `pending` DT steps behind the plant's
clock; the drives' shafts are the predicted cranks (`cranks`). Readers: Plant.cranks (the
encoders' truth, now), Plant.view (the bodies extrapolated over `lag` at their velocities: ½·a·lag²,
≤ 1 µm for the ball under gravity at 0.4 ms), the rest reads d as it is (≤ (K−1)·DT old). Python
that sets the state (Plant.restore) starts a new macro (`reset`); `flush` (Plant.flush) steps
MuJoCo over the pending steps now.
"""

from __future__ import annotations

import numpy as np

from plant import multirate as MR


class Macro:
    def __init__(self, n: int, nv: int, macro: int, gear: float, dt: float):
        self.arrays = MR.arrays(n, nv, macro, gear)
        self.MI, self.MF, self.MV, self.MA, self.MW = self.arrays
        self.dt = dt

    @property
    def on(self) -> bool:
        return bool(self.MI[MR.ON])

    @property
    def macro(self) -> int:
        return int(self.MI[MR.K])

    def pending(self) -> int:
        """DT steps MuJoCo's state is behind the plant's clock."""
        return int(self.MI[MR.J]) if self.MI[MR.COARSE] else 0

    def arm_flush(self) -> bool:
        """A macro pending: the kernel's next call closes it (plant/stepper.py `steps`)."""
        if self.pending():
            self.MI[MR.FLUSH] = 1
        return bool(self.MI[MR.FLUSH])

    def lag(self) -> float:
        return self.pending() * self.dt

    def cranks(self) -> tuple[np.ndarray, np.ndarray]:
        """The predicted crank angles (rad, MJCF A qpos) and rates (rad/s), now."""
        return self.MV[MR.QP].copy(), self.MV[MR.VP].copy()

    def reset(self) -> None:
        """Python set the state (restore, a forward): no macro pending, A measured anew."""
        self.MI[[MR.J, MR.COARSE, MR.RESTING, MR.AOK, MR.FLUSH, MR.STILL_N]] = 0
        self.MW[:] = 0.0
        self.MF[MR.QUIET] = np.nan

    def stats(self) -> dict:
        """What the macro did: coarse macros, fine steps, mj_steps, A refreshes; the corrector's gap
        (motor rad, rad/s: the prediction against MuJoCo at each coarse macro's end)."""
        MI, MF = self.MI, self.MF
        n = MF[MR.NGAP]
        return {
            "macro": self.macro,
            "coarse": int(MI[MR.NCOARSE]),
            "held": int(MI[MR.NHELD]),
            "fine": int(MI[MR.NFINE]),
            "mj_steps": int(MI[MR.NMJ]),
            "a_refresh": int(MI[MR.NFD]),
            "gap_max": float(MF[MR.DQMAX]),
            "gap_rms": float(np.sqrt(MF[MR.DQSS] / n)) if n else 0.0,
            "gap_w_max": float(MF[MR.DWMAX]),
        }
