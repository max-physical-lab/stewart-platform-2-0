"""The drives' response (docs/bringup.md §3): td, kp, kv and the ceilings' scale (→ J0) of the legs, fitted to the crank
angles the host sent and the encoders read back.

The stream is host/rules/excite.py's `excite` (pose about home).
`fit` runs the cascade (ident/cascade.py) over the sent targets from the first read and least-squares the end-to-end
response of all six legs at once: kp, kv_eff = kv·J0/(J0 + Jr), the accelerating and braking ceilings' scales on the
nominal 24 V tables (hw/servo.py with_vdc) shared; td (host tick → the shaft starts: the F5's delay, the
firmware's, the bus's) and gamma (gravity and friction) per leg. J0 = what the accelerating ceiling says: accel ceiling
= τ/(J0 + Jr) with the torque curve τ(ω) the nominal's (the bench's Kt, the supply): J0 and Kt are not separable
without a current read (servo42d-model.md §3), so J0 here is "the rotor inertia under the bench's torque", the quantity
the sim takes (`j0`). Jr, the plate's and legs' load reflected to the motor, is the host's own model (`effective`).
"""

from __future__ import annotations

from itertools import pairwise

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from plant.kernel import AMAX, KP, KV, NDQ, NP, pack
from hw.servo import MACHINE_VDC, RPM, load, with_vdc
from host.rules.excite import T_MULTI

from host.cal.calibrate import HOME
from .cascade import HOLD, simulate
from hw.params import drive
from hw.servo import RPM_MAX

SKIP = 0.5  # s of the stream not fitted (the fade-in)
RPM_CAP = RPM_MAX  # the motor-speed cap the fit reads (hw/servo.py RPM_MAX: one owner)


@dataclass
class Fit:
    kp: float
    kv: float  # kv_eff
    c_acc: float
    c_brk: float
    td: np.ndarray  # (6,) s
    gamma: np.ndarray  # (6,) rad/s²
    sd: dict  # 1σ of kp, kv, c_acc (and td, gamma arrays); c_brk is held, so it has none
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
    P[NP : NP + n] *= c_acc
    P[NP + n : NP + 2 * n] *= c_brk
    return P


def effective(rig: dict, run, pose=HOME) -> float:
    """What the ceilings meet besides the rotor J0 (kg·m², motor side): the drive's own rotating parts (pulleys and belts,
    the gearbox's groups less the rotor; docs/hardware/servo42d-model.md: J0 128 g·cm² and J_part, weighed) plus the load: the
    Rayleigh quotient of the host's load matrix (M less the armature, through η·N²) over the crank steps the host sent. Six legs
    moving together share the plate, so the quotient, not a leg's own diagonal."""
    from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy

    d = drive(rig, load()[1]["j0"])
    eta_n2 = d["efficiency"] * d["ratio"] ** 2
    parts = (
        d["inertia"] - eta_n2 * load()[1]["j0"]
    ) / eta_n2  # the armature the rotor does not account for, motor side
    M = model_for(rig).model(np.asarray(pose, float))["M"] - d["inertia"] * np.eye(
        M_N
    )  # one compiled model per rig (1.5 s to compile)
    dq = np.diff(run.sent, axis=0)
    edge = dq[np.linalg.norm(dq, axis=1) > 0.2 * np.linalg.norm(dq, axis=1).max()]
    R = edge.T @ edge
    return float(np.trace(M @ R) / np.trace(R) / eta_n2) + parts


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
        return np.concatenate(
            [
                simulate(P, self.run.tick_t, xc, self.v_cap, x[4 + i], x[4 + n + i], tr, y[0], out, HOLD) - y
                for i, (tr, y, xc, out) in enumerate(self.legs)
            ]
        )

    def res(self, x) -> np.ndarray:
        return self.w * self.raw(x)


def _solve(pr: Problem, x: np.ndarray, free: np.ndarray):
    """Least squares over the entries `free` of x (the rest held); (x, sd of the free entries, residual vector)."""

    def f(z):
        y = x.copy()
        y[free] = z
        return pr.res(y)

    sol = least_squares(
        f,
        x[free],
        bounds=(pr.lo[free], pr.hi[free]),
        x_scale=pr.scale[free],
        diff_step=1e-4,  # pyright: ignore[reportArgumentType] scipy documents diff_step as array_like: scalar is valid (stub is 1-D only)
        max_nfev=80,
    )
    r = sol.fun
    J = np.asarray(sol.jac, float)  # the default dense jac (the stub types it sparse|LinearOperator|dense)
    cov = np.linalg.pinv(J.T @ J) * float(r @ r) / max(len(r) - len(free), 1)
    out = x.copy()
    out[free] = sol.x
    return out, np.sqrt(np.diag(cov)), r


def fit(run, ratio: float, vdc: float = MACHINE_VDC, rpm: float = RPM_CAP, start: float = SKIP) -> Fit:
    """All six legs of a Run (host/tapes/runlog.py) of the `excite` stream; ratio: the gear ratio N. Two stages, because the big
    squares' transients (ceilings, speed cap) are modelled to ~0.07 rad of motor while the multisine's linear response is
    to 0.002: fitted together, kp and kv are bent to the big squares (kv 3–4× off). (1) kp, kv, td, γ on the multisine
    only (the ceilings are not reached: c = 1); (2) the acceleration ceiling's scale c_acc (and td, γ) on the whole stream,
    kp and kv held. c_brk is held at its nominal 1.0: its column of the Jacobian is singular (the sd is NaN), and on identical
    data the free fit wandered 0.45–4.1 between two machines, which moved c_acc and so J0 by 1.4 % (#307)."""
    pr = Problem(run, ratio, vdc, rpm, start)
    n = pr.n
    lin = np.r_[0, 1, np.arange(4, 4 + 2 * n)]
    ceil = np.r_[2, np.arange(4, 4 + 2 * n)]
    pr.w = (pr.t - run.tick_t[0] < T_MULTI).astype(float)
    x, sd1, _ = _solve(pr, pr.x0, lin)
    pr.w = np.ones(len(pr.t))
    x, sd2, r = _solve(pr, x, ceil)
    cuts = np.cumsum([0] + [len(y) for _, y, _, _ in pr.legs])
    rms = np.array([np.sqrt(np.mean(r[a:b] ** 2)) for a, b in pairwise(cuts)])
    kp, kv, c_acc, c_brk = (float(v) for v in x[:4])
    return Fit(
        kp,
        kv,
        c_acc,
        c_brk,
        x[4 : 4 + n],
        x[4 + n :],
        {"kp": sd1[0], "kv": sd1[1], "c_acc": sd2[0], "td": sd2[1 : 1 + n], "gamma": sd2[1 + n :]},
        rms,
    )


def physical(kp: float, kv: float, j0: float, td: float) -> None:
    """A fit is a result only when the drive it describes is physical: the gains, the inertia and the delay are all positive. A fit that is
    not is an error (#1293), not a value to simulate: a ceiling scale past J0n / Jr gives a negative J0, and a candidate built from it
    fails in the simulator (NaN targets at boot, #1293 probe 28793)."""
    bad = {k: v for k, v in (("kp", kp), ("kv", kv), ("J0", j0), ("td", td)) if not v > 0}  # NaN is not > 0: it counts
    if bad:
        raise ValueError(
            f"non-physical fit {bad} (kp, kv, J0 in kg·m², td in s: each must be > 0): the drive is not identified"
        )


def params(f: Fit, rig: dict, run) -> np.ndarray:
    """A fit as the parameter vector of indirect inference: [kp, kv (the plant's, at the fit's J0), J0 (kg·m²), td (s, the leg mean: host
    tick → shaft starts)]. ValueError when the fit is not physical (`physical`)."""
    j0n, jr = load()[1]["j0"], effective(rig, run)
    j0, td = f.j0(j0n, jr), float(f.td.mean())
    kv = f.kv * (j0 + jr) / j0 if j0 else float("nan")
    physical(f.kp, kv, j0, td)
    return np.array([f.kp, kv, j0, td])


def indirect(
    run, ratio: float, rig: dict, plant, sims: int = 6, tol: float = 1e-3, cap: float = 0.1
) -> tuple[np.ndarray, Fit, list]:
    """Indirect inference (Gouriéroux, Monfort & Renault 1993): the decoupled fit `fit` (the auxiliary estimator) is biased on the
    simulated machine by a smooth map f, and f(θ_true) = θ̂ exactly when the simulator reproduces the measured run's process. So θ*
    solves g(θ) = f(θ) − θ̂ = 0, found by Broyden's good method in scaled coordinates u = (log J0, log kp, log kv, td / θ̂.td).
    f ≈ θ + bias, so ∂g/∂u ≈ I: B_0 = I, one simulation per evaluation (`plant(kp, kv, j0, td) -> stream Run`, the candidate world),
    each step clipped to `cap` per component and halved while ‖g‖ grows. Stops when every component of g is below `tol`, or after
    `sims` simulations (the first at θ̂).
    -> (θ of the smallest ‖g‖ seen, the measured run's fit, the history of (θ, f(θ), ‖g‖) per simulation)."""
    f_hat = fit(run, ratio)
    th_hat = params(f_hat, rig, run)
    td_s = th_hat[3]

    def to_u(th):
        return np.array([np.log(th[2]), np.log(th[0]), np.log(th[1]), th[3] / td_s])

    def to_th(u):
        return np.array([np.exp(u[1]), np.exp(u[2]), np.exp(u[0]), u[3] * td_s])

    u_hat = to_u(th_hat)
    hist: list = []

    def evaluate(u):  # one simulation: g in u coordinates, θ, f(θ)
        th = to_th(u)
        s_run = plant(*th)
        f = params(fit(s_run, ratio), rig, s_run)
        g = to_u(f) - u_hat
        hist.append((th.copy(), f.copy(), float(np.linalg.norm(g))))
        return g, th

    u = u_hat.copy()
    g, _ = evaluate(u)  # θ_0 = θ̂
    B = np.eye(4)
    while len(hist) < sims and np.max(np.abs(g)) >= tol:
        du = np.clip(-np.linalg.solve(B, g), -cap, cap)
        lam = 1.0
        g_new, _ = evaluate(u + du)
        while np.linalg.norm(g_new) > np.linalg.norm(g) and len(hist) < sims:
            lam /= 2
            g_new, _ = evaluate(u + lam * du)
        if np.linalg.norm(g_new) > np.linalg.norm(g):
            break  # no decrease within the budget
        s, y = lam * du, g_new - g
        B = B + np.outer(y - B @ s, s) / (s @ s)  # Broyden's good update
        u, g = u + s, g_new
    best = min(range(len(hist)), key=lambda k: hist[k][2])
    return hist[best][0], f_hat, hist
