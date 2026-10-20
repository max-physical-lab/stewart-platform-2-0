"""The drives' response (docs/bringup.md §3): td, kp, kv and the ceilings' scale (→ J0) of the legs, fitted to the crank
angles the host sent and the encoders read back.

`excite` is the stream (pose about home): a multisine 2–79 Hz for the linear gains and delay, then big heave and roll
squares at periods incommensurate with the 100 Hz reads (each step is seen at a new phase), which drive the drive to
its speed and torque ceilings, then small squares that ring at the loop's own frequency (what puts kv in reach).
`fit` runs the cascade (ident/cascade.py) over the sent targets from the first read and least-squares the end-to-end
response of all six legs at once: kp, kv_eff = kv·J0/(J0 + Jr), the accelerating and braking ceilings' scales on the
nominal 24 V tables (balance/servo.py with_vdc) shared; td (host tick → the shaft starts: the F5's delay, the
firmware's, the bus's) and gamma (gravity and friction) per leg. J0 = what the accelerating ceiling says: accel ceiling
= τ/(J0 + Jr) with the torque curve τ(ω) the nominal's (the bench's Kt, the supply): J0 and Kt are not separable
without a current read (servo42d-model.md §3), so J0 here is "the rotor inertia under the bench's torque", the quantity
the sim takes (`j0`). Jr, the plate's and legs' load reflected to the motor, is the host's own model (`reflected`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from balance.kernel import AMAX, KP, KV, NDQ, NP, pack
from balance.servo import MACHINE_VDC, RPM, load, with_vdc

from .cascade import simulate

T_MULTI, T_BIG, T_END = 7.0, 14.0, 19.0  # s: the multisine ends, the big squares end, the small squares end
SINES = ((2.0, 3.0, 0.0, 0.0), (4.6, 0.0, 1.5, 0.0), (7.3, 0.0, 0.0, 1.2), (11.0, 0.0, 0.0, 0.8),
         (17.0, 0.4, 0.0, 0.0), (23.0, 0.0, 0.25, 0.0), (31.0, 0.0, 0.0, 0.2),
         (43.0, 0.1, 0.0, 0.0), (61.0, 0.0, 0.03, 0.0), (79.0, 0.0, 0.0, 0.02))  # Hz, heave mm, roll°, pitch°: past
# the reads' 50 Hz Nyquist the model sees what aliases
BIG = (8.0, 3.0, 0.307, 0.431)  # heave mm, roll deg, their periods s
SMALL = (0.5, 0.08, 0.263, 0.347)
HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
SKIP = 0.5  # s of the stream not fitted (the fade-in)
RPM_CAP = 2500.0  # the F5 speed field the host sends (balance/servo.py RPM_MAX)


def excite(t: float, scale: float = 1.0) -> np.ndarray:
    """The pose (mm, deg) streamed at s after the start; `scale` < 1 shrinks it about home (a dry run: it does not reach
    the ceilings, so only the delay and the gains are fitted from it)."""
    return HOME + scale * (_excite(t) - HOME)


def _excite(t: float) -> np.ndarray:
    f = min(t / 0.5, 1.0)
    f = f * f * (3 - 2 * f)
    if t < T_MULTI:
        d = sum(np.array([0, 0, z, r, p, 0.0]) * np.sin(2 * np.pi * hz * t + 0.9 * i)
                for i, (hz, z, r, p) in enumerate(SINES))
        return HOME + f * d
    z, r, pz, pr = BIG if t < T_BIG else SMALL
    s = lambda period: 1.0 if (t // (period / 2)) % 2 == 0 else -1.0  # noqa: E731
    return HOME + np.array([0, 0, z * s(pz), r * s(pr), 0, 0])


@dataclass
class Fit:
    kp: float
    kv: float  # kv_eff
    c_acc: float
    c_brk: float
    td: np.ndarray  # (6,) s
    gamma: np.ndarray  # (6,) rad/s²
    sd: dict  # 1σ of kp, kv, c_acc, c_brk (and td, gamma arrays)
    rms: np.ndarray  # (6,) rad (motor): each leg's residual

    def j0(self, j0_nom: float, jr: float) -> float:
        """The rotor inertia the accelerating ceiling implies: the nominal tables are τ/J0_nom, the fit says τ/(J0 + Jr)."""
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


def reflected(rig: dict, pose=HOME) -> np.ndarray:
    """(6,) the plate's and legs' inertia at each crank seen from its motor (kg·m²): the host's model
    (host/dynamics.py M less the drive's own armature), through η·N²."""
    from balance.params import drive
    from host.dynamics import Dynamics
    d = drive(rig, load()[1]["j0"])
    M = Dynamics(rig).model(np.asarray(pose, float))["M"]
    return (np.diag(M) - d["inertia"]) / (d["efficiency"] * d["ratio"] ** 2)


def effective(rig: dict, run, pose=HOME) -> float:
    """The load inertia seen from the motor along the motion the stream actually made (kg·m²): the Rayleigh quotient of
    the host's load matrix (M less the armature, through η·N²) over the crank steps the host sent. What the ceilings
    meet is this, not a leg's own diagonal: six legs moving together share the plate."""
    from balance.params import drive
    from host.dynamics import Dynamics
    d = drive(rig, load()[1]["j0"])
    M = Dynamics(rig).model(np.asarray(pose, float))["M"] - d["inertia"] * np.eye(M_N)
    dq = np.diff(run.sent, axis=0)
    edge = dq[np.linalg.norm(dq, axis=1) > 0.2 * np.linalg.norm(dq, axis=1).max()]
    R = edge.T @ edge
    return float(np.trace(M @ R) / np.trace(R) / (d["efficiency"] * d["ratio"] ** 2))


M_N = 6


class Problem:
    """The least-squares problem of a Run: `res(x)` for x = [kp, kv, c_acc, c_brk, td × 6, γ × 6] (the residual of every read
    of every leg, motor rad, in leg order; `t` the reads' times), the start `x0`, the bounds and step scales."""

    def __init__(self, run, ratio: float, vdc: float = MACHINE_VDC, rpm: float = RPM_CAP, start: float = SKIP) -> None:
        self.P0, p0, _ = nominal(vdc)
        self.run, self.v_cap, self.n = run, rpm * RPM, run.sent.shape[1]
        n = self.n
        self.legs = []
        for i in range(n):
            tr, qr = run.reads(i)
            keep = tr >= tr[0] + start
            self.legs.append((tr[keep], ratio * qr[keep], ratio * run.sent[:, i], np.empty(keep.sum())))
        self.t = np.concatenate([tr for tr, *_ in self.legs])
        self.w = np.ones(len(self.t))  # per-read weights on the residual
        self.x0 = np.r_[p0["kp"], p0["kv"], 1.0, 1.0, np.full(n, 2 * p0["td"]), np.zeros(n)]
        self.scale = np.r_[100.0, 100.0, 0.3, 0.3, np.full(n, 1e-3), np.full(n, 500.0)]
        self.lo = np.r_[20, 20, 0.1, 0.1, np.zeros(n), np.full(n, -1e4)]
        self.hi = np.r_[3000, 3000, 6.0, 6.0, np.full(n, 0.03), np.full(n, 1e4)]

    def raw(self, x) -> np.ndarray:
        n, P = self.n, scaled(self.P0, *x[:4])
        return np.concatenate([simulate(P, self.run.tick_t, xc, self.v_cap, x[4 + i], x[4 + n + i], tr, y[0], out) - y
                               for i, (tr, y, xc, out) in enumerate(self.legs)])

    def res(self, x) -> np.ndarray:
        return self.w * self.raw(x)


def _solve(pr: Problem, x: np.ndarray, free: np.ndarray):
    """Least squares over the entries `free` of x (the rest held); (x, sd of the free entries, residual vector)."""
    def f(z):
        y = x.copy()
        y[free] = z
        return pr.res(y)

    sol = least_squares(f, x[free], bounds=(pr.lo[free], pr.hi[free]), x_scale=pr.scale[free], diff_step=1e-4, max_nfev=80)
    r = sol.fun
    cov = np.linalg.pinv(sol.jac.T @ sol.jac) * float(r @ r) / max(len(r) - len(free), 1)
    out = x.copy()
    out[free] = sol.x
    return out, np.sqrt(np.diag(cov)), r


def fit(run, ratio: float, vdc: float = MACHINE_VDC, rpm: float = RPM_CAP, start: float = SKIP) -> Fit:
    """All six legs of a Run (ident/log.py) of the `excite` stream; ratio: the gear ratio N. Two stages, because the big
    squares' transients (ceilings, speed cap) are modelled to ~0.07 rad of motor while the multisine's linear response is
    to 0.002: fitted together, kp and kv are bent to the big squares (kv 3–4× off). (1) kp, kv, td, γ on the multisine
    only (the ceilings are not reached: c = 1); (2) the ceilings' scales c_acc, c_brk (and td, γ) on the whole stream,
    kp and kv held."""
    pr = Problem(run, ratio, vdc, rpm, start)
    n = pr.n
    lin = np.r_[0, 1, np.arange(4, 4 + 2 * n)]
    ceil = np.r_[2, 3, np.arange(4, 4 + 2 * n)]
    pr.w = (pr.t - run.tick_t[0] < T_MULTI).astype(float)
    x, sd1, _ = _solve(pr, pr.x0, lin)
    pr.w = np.ones(len(pr.t))
    x, sd2, r = _solve(pr, x, ceil)
    cuts = np.cumsum([0] + [len(y) for _, y, _, _ in pr.legs])
    rms = np.array([np.sqrt(np.mean(r[a:b] ** 2)) for a, b in zip(cuts[:-1], cuts[1:])])
    kp, kv, c_acc, c_brk = (float(v) for v in x[:4])
    return Fit(kp, kv, c_acc, c_brk, x[4:4 + n], x[4 + n:],
               {"kp": sd1[0], "kv": sd1[1], "c_acc": sd2[0], "c_brk": sd2[1], "td": sd2[2:2 + n], "gamma": sd2[2 + n:]}, rms)


# What the joint fit allows each source for (log-sd, relative): the multisine's kp, kv_eff carry a model bias the tap does not
# (the cascade copy leaves a little out: kp reads 5–10 % low), so they are the loose priors; the ceilings' J0 is good to a few
# per cent (docs/bringup.md §3); the tap's waveform is matched to SD_WAVE of its own rms per read.
SD_MULTISINE, SD_J0, SD_WAVE = 0.10, 0.06, 0.02
GRID = (-0.2, -0.1, 0.0, 0.1, 0.2)  # log-scale offsets of the start grid, kp and kv


def fit_joint(run, ratio: float, tap_run, model, rig: dict, vdc: float = MACHINE_VDC, rpm: float = RPM_CAP) -> Fit:
    """`fit`, then (kp, kv, J0) re-solved against the tap too: `tap_run` (a Run of a hammer tap, ident/sim.py `tap`) is matched
    by `model(kp, kv, j0)` -> (t, cranks): the simulated machine's own trace of that hammer for a drive scaled by those off
    the fitted one (ident/tapfit.py; sim.tap_trace behind it). The tap pins the stiffness and damping directly, the multisine's
    kp and kv_eff and the ceilings' J0 are priors; then td, γ are refitted with the stiffness held (kp and td trade in the
    multisine alone)."""
    from . import tapfit
    f0 = fit(run, ratio, vdc, rpm)
    p, fixed = load()
    j0n, jr = fixed["j0"], effective(rig, run)
    j0_c = f0.j0(j0n, jr)
    onset, data = tapfit.window(tap_run)
    scale = float(np.sqrt(np.mean(np.concatenate([d for _, d in data]) ** 2)))
    cache: dict = {}

    def trace(z):
        key = tuple(np.round(z, 9))
        if key not in cache:
            cache[key] = model(*np.exp(z))
        return cache[key]

    def res(x):
        z, shift = x[:3], x[3]
        kp, kv, j0 = np.exp(z)
        rho = j0 * j0n / (j0 * j0n + jr)
        w = tapfit.residuals(data, trace(z), shift, scale) / SD_WAVE
        return np.r_[w / np.sqrt(len(w)), np.log(kp * p["kp"] / f0.kp) / SD_MULTISINE, np.log(kv * p["kv"] * rho / f0.kv) / SD_MULTISINE,
                     np.log(j0 * j0n / j0_c) / SD_J0]

    x0 = np.r_[np.log([f0.kp / p["kp"], f0.kv * (j0_c + jr) / j0_c / p["kv"], j0_c / j0n]), 0.0]  # (kv_eff = kv·J0/(J0 + Jr))
    # the waveform's surface is narrow and rough in (kp, kv): a coarse grid about the multisine's values picks the start
    grid = [x0 + np.array([a, b, 0.0, 0.0]) for a in GRID for b in GRID]
    x0 = min(grid, key=lambda x: float(np.sum(res(x) ** 2)))
    sol = least_squares(res, x0, x_scale=[0.1, 0.1, 0.1, 0.002], diff_step=[0.02, 0.02, 0.02, 0.2], max_nfev=12)
    kp, kv, j0 = np.exp(sol.x[:3]) * np.array([p["kp"], p["kv"], j0n])
    kv_eff, c_acc = kv * j0 / (j0 + jr), j0n / (j0 + jr)
    pr = Problem(run, ratio, vdc, rpm)
    n = pr.n
    x = np.r_[kp, kv_eff, c_acc, f0.c_brk, f0.td, f0.gamma]
    x, sd, r = _solve(pr, x, np.arange(4, 4 + 2 * n))
    cuts = np.cumsum([0] + [len(y) for _, y, _, _ in pr.legs])
    rms = np.array([np.sqrt(np.mean(r[a:b] ** 2)) for a, b in zip(cuts[:-1], cuts[1:])])
    return Fit(float(kp), float(kv_eff), float(c_acc), f0.c_brk, x[4:4 + n], x[4 + n:],
               {**f0.sd, "td": sd[:n], "gamma": sd[n:]}, rms)
