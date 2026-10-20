"""The drives' response (docs/bringup.md §3): td, kp, kv and the ceilings' scale (→ J0) of every leg, fitted to the
crank angles the host sent and the encoders read back.

`excite` is the stream (pose about home): a multisine 2–31 Hz for the linear gains and delay, then heave and roll
squares at periods incommensurate with the 100 Hz reads (each step is seen at a new phase), which drive the drive to
its speed and torque ceilings. `fit_leg` runs the cascade (ident/cascade.py) over the sent targets from the first
read and least-squares the end-to-end response: td (host tick → the shaft starts: the F5's delay, the firmware's,
the bus's), kp, kv_eff = kv·J0/(J0 + Jr), the accelerating and braking ceilings' scales on the nominal 24 V tables
(balance/servo.py with_vdc), and gamma. J0 = what the ceilings say: accel ceiling = τ/(J0 + Jr) with the torque
curve τ(ω) the nominal's (the bench's Kt, the supply): J0 and Kt are not separable without a current read
(servo42d-model.md §3), so J0 here is "the rotor inertia under the bench's torque", the quantity the sim takes.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from balance.kernel import AMAX, KP, KV, NDQ, NP, pack
from balance.servo import MACHINE_VDC, RPM, load, with_vdc

from .cascade import simulate

T_MULTI, T_END = 7.0, 14.0  # s: the multisine ends, the squares end
SINES = ((2.0, 3.0, 0.0, 0.0), (4.6, 0.0, 1.5, 0.0), (7.3, 0.0, 0.0, 1.2), (11.0, 0.0, 0.0, 0.8),
         (17.0, 0.4, 0.0, 0.0), (23.0, 0.0, 0.25, 0.0), (31.0, 0.0, 0.0, 0.2),
         (43.0, 0.1, 0.0, 0.0), (61.0, 0.0, 0.03, 0.0), (79.0, 0.0, 0.0, 0.02))  # Hz, heave mm, roll°, pitch°: past
# the reads' 50 Hz Nyquist the model sees what aliases (the squares' edges and these put kv in reach)
STEP_Z, STEP_ROLL, PERIOD_Z, PERIOD_ROLL = 8.0, 3.0, 0.307, 0.431  # mm, deg, s
HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
SKIP = 0.5  # s of the stream not fitted (the fade-in)
NAMES = ("td", "kp", "kv", "c_acc", "c_brk", "gamma")


def excite(t: float) -> np.ndarray:
    """The pose (mm, deg) streamed at s after the start."""
    f = min(t / 0.5, 1.0)
    f = f * f * (3 - 2 * f)
    if t < T_MULTI:
        d = sum(np.array([0, 0, z, r, p, 0.0]) * np.sin(2 * np.pi * hz * t + 0.9 * i)
                for i, (hz, z, r, p) in enumerate(SINES))
        return HOME + f * d
    s = lambda period: 1.0 if (t // (period / 2)) % 2 == 0 else -1.0  # noqa: E731
    return HOME + np.array([0, 0, STEP_Z * s(PERIOD_Z), STEP_ROLL * s(PERIOD_ROLL), 0, 0])


@dataclass
class Leg:
    td: float
    kp: float
    kv: float  # kv_eff
    c_acc: float
    c_brk: float
    gamma: float
    rms: float  # rad (motor): the fit's residual
    sd: np.ndarray  # 1σ of NAMES from the Jacobian

    def j0(self, j0_nom: float, jr: float) -> float:
        """The rotor inertia the accelerating ceiling implies: nominal tables are τ/J0_nom, the fit says τ/(J0 + Jr)."""
        return j0_nom / self.c_acc - jr


def nominal(vdc: float = MACHINE_VDC) -> tuple[np.ndarray, dict, float]:
    """(P packed, params, J0 kg·m²) of the fitted drive at the machine's supply."""
    p, fixed = load()
    q = with_vdc(p, fixed, vdc)
    return pack(q), q, fixed["j0"]


def scaled(P0: np.ndarray, kp: float, kv: float, c_acc: float, c_brk: float) -> np.ndarray:
    P = P0.copy()
    n = int(P[NDQ])
    P[KP], P[KV], P[AMAX] = kp, kv, P0[AMAX] * c_acc
    P[NP:NP + n] *= c_acc
    P[NP + n:NP + 2 * n] *= c_brk
    return P


def fit_leg(t_cmd, q_cmd, t_read, q_read, ratio: float, P0: np.ndarray, p0: dict, v_cap: float,
            start: float = SKIP, x0=None) -> Leg:
    """One leg: sent crank targets q_cmd at host times t_cmd, encoder reads q_read at t_read (crank rad)."""
    keep = t_read >= t_read[0] + start
    tr, yr = t_read[keep], ratio * q_read[keep]
    x_cmd = ratio * np.asarray(q_cmd)
    out = np.empty(len(tr))
    x0 = [p0["td"] * 2, p0["kp"], p0["kv"], 1.0, 1.0, 0.0] if x0 is None else x0
    scale = np.array([1e-3, 100.0, 100.0, 0.3, 0.3, 500.0])
    lo, hi = np.array([0.0, 20, 20, 0.1, 0.1, -1e4]), np.array([0.03, 3000, 3000, 6.0, 6.0, 1e4])

    def res(x):
        P = scaled(P0, x[1], x[2], x[3], x[4])
        return simulate(P, t_cmd, x_cmd, v_cap, x[0], x[5], tr, yr[0], out) - yr

    sol = least_squares(res, x0, bounds=(lo, hi), x_scale=scale, diff_step=1e-4, max_nfev=60)
    r = sol.fun
    s2 = float(r @ r) / max(len(r) - len(x0), 1)
    cov = np.linalg.pinv(sol.jac.T @ sol.jac) * s2
    return Leg(*map(float, sol.x), rms=float(np.sqrt(np.mean(r ** 2))), sd=np.sqrt(np.diag(cov)))


def fit(run, ratio: float, vdc: float = MACHINE_VDC, rpm: float | None = None) -> list[Leg]:
    """Every leg of a Run (ident/log.py) of the `excite` stream."""
    from balance.servo import F5_RPM_MAX  # noqa: F401
    P0, p0, _ = nominal(vdc)
    v_cap = (rpm if rpm is not None else 2500.0) * RPM
    legs = []
    for i in range(run.sent.shape[1]):
        tr, qr = run.reads(i)
        legs.append(fit_leg(run.tick_t, run.sent[:, i], tr, qr, ratio, P0, p0, v_cap))
    return legs
