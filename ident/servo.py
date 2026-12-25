"""The drives' response (docs/bringup.md §3): kp, kv and td of the legs, fitted to the crank angles the host sent and the
encoders read back. J0 is not fitted (#1293): it is the bench's value, `j0`.

The stream is host/rules/excite.py's `excite` (pose about home).
`fit` runs the cascade (ident/cascade.py) over the sent targets from the first read and least-squares the end-to-end
response of all six legs at once, over the multisine window: kp, kv_eff = kv·J0/(J0 + Jr), and td (host tick → the shaft
starts: the F5's delay, the firmware's, the bus's) and gamma (gravity and friction) per leg. The stream's acceleration is
inside the admitted cap (A_PLAN), so the torque ceilings are not reached: the nominal tables stand and none is fitted.
Jr, the plate's and legs' load reflected to the motor, is the host's own model (`effective`).

    uv run python -m ident.servo TAPE    # one recorded `excite` routine -> the drive's kp, kv, td (`indirect`)
"""

from __future__ import annotations

import argparse
import json
from itertools import pairwise

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from plant.kernel import KP, KV, pack
from plant.plant import ASSETS
from hw.servo import MACHINE_VDC, RPM, load, with_vdc
from host.rules.excite import T_MULTI

from host.cal.calibrate import HOME
from host.tapes.runlog import RunLog
from host.tapes.tape import run_meta
from .cascade import HOLD, simulate
from .sim import candidate, chain_delay
from hw.params import drive
from hw.servo import RPM_MAX

SKIP = 0.5  # s of the stream not fitted (the fade-in)
RPM_CAP = RPM_MAX  # the motor-speed cap the fit reads (hw/servo.py RPM_MAX: one owner)


@dataclass
class Fit:
    kp: float
    kv: float  # kv_eff
    td: np.ndarray  # (6,) s
    gamma: np.ndarray  # (6,) rad/s²
    sd: dict  # 1σ of kp, kv, and the td and gamma arrays
    rms: np.ndarray  # (6,) rad (motor): each leg's residual


def j0() -> float:
    """The rotor inertia J0 (kg·m²), fixed and not identified (#1293). It is the bench's value, `fixed.j0` of the servo fit
    (`npm run servo`, from mech/servo_bench.py; the sim's nominal too): J0 = J_b − J_part from the printed-load bench of
    2026-10-17 (bench/results/2026-10-17-servo42d-load), 128 g·cm² (docs/mechanics.md §2); the split of the arm's mass leaves
    80–165 g·cm² (the sensitivity of the twin to it: docs/bringup.md §3). It is the last physical identification before
    0df99013b; no REAL one exists. The response fixes kv_eff = kv·J0/(J0 + Jr) (the plant's kv is kv_eff·(J0 + Jr)/J0 at this
    J0), but kv does not absorb an error in J0: ±20% leaves a crank residual of ~0.06° on the SIM stream (docs/bringup.md §3)."""
    return load()[1]["j0"]


def nominal(vdc: float = MACHINE_VDC) -> tuple[np.ndarray, dict, float]:
    """(P packed, params, J0 kg·m²) of the fitted drive at the machine's supply."""
    p, fixed = load()
    q = with_vdc(p, fixed, vdc)
    return pack(q), q, j0()


def with_gains(P0: np.ndarray, kp: float, kv: float) -> np.ndarray:
    """The nominal plant with the fitted gains; the ceilings stay the nominal's (not fitted)."""
    P = P0.copy()
    P[KP], P[KV] = kp, kv
    return P


def effective(rig: dict, run, pose=HOME) -> float:
    """The inertia besides the rotor J0 (kg·m², motor side): the drive's own rotating parts (pulleys and belts, the gearbox's groups
    less the rotor; docs/hardware/servo42d-model.md: J0 128 g·cm² and J_part, weighed) plus the load: the Rayleigh quotient of the
    host's load matrix (M less the armature, through η·N²) over the crank steps the host sent. Six legs moving together share the
    plate, so the quotient, not a leg's own diagonal."""
    from host.rules.dynamics import model_for  # lazy: defers coal/mujoco/numba/scipy

    J = j0()
    d = drive(rig, J)
    eta_n2 = d["efficiency"] * d["ratio"] ** 2
    parts = (d["inertia"] - eta_n2 * J) / eta_n2  # the armature the rotor does not account for, motor side
    M = model_for(rig).model(np.asarray(pose, float))["M"] - d["inertia"] * np.eye(
        M_N
    )  # one compiled model per rig (1.5 s to compile)
    dq = np.diff(run.sent, axis=0)
    edge = dq[np.linalg.norm(dq, axis=1) > 0.2 * np.linalg.norm(dq, axis=1).max()]
    R = edge.T @ edge
    return float(np.trace(M @ R) / np.trace(R) / eta_n2) + parts


M_N = 6


class Problem:
    """The least-squares problem of a Run: `res(x)` for x = [kp, kv, td × 6, γ × 6] (the residual of every read of every leg,
    motor rad, in leg order; `t` the reads' times), the start `x0`, the bounds and step scales."""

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
        self.x0 = np.r_[p0["kp"], p0["kv"], np.full(n, 2 * p0["td"]), np.zeros(n)]
        self.scale = np.r_[100.0, 100.0, np.full(n, 1e-3), np.full(n, 500.0)]
        self.lo = np.r_[20, 20, np.zeros(n), np.full(n, -1e4)]
        self.hi = np.r_[3000, 3000, np.full(n, 0.03), np.full(n, 1e4)]

    def raw(self, x) -> np.ndarray:
        n, P = self.n, with_gains(self.P0, *x[:2])
        return np.concatenate(
            [
                simulate(P, self.run.tick_t, xc, self.v_cap, x[2 + i], x[2 + n + i], tr, y[0], out, HOLD) - y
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
    dof = int(np.count_nonzero(pr.w)) - len(free)  # the weighted reads, not the record's zero-weighted ones
    cov = np.linalg.pinv(J.T @ J) * float(r @ r) / max(dof, 1)
    out = x.copy()
    out[free] = sol.x
    return out, np.sqrt(np.diag(cov)), r


def fit(run, ratio: float, vdc: float = MACHINE_VDC, rpm: float = RPM_CAP, start: float = SKIP) -> Fit:
    """All six legs of a Run (host/tapes/runlog.py) of the `excite` stream; ratio: the gear ratio N. kp, kv and per-leg td, γ are
    least-squared over the multisine window (T_MULTI: the record past it is the settle, not weighted). J0 is not in the fit (#1293:
    `j0`), and neither are the ceilings: the admitted stream never reaches them, so the nominal tables stand."""
    pr = Problem(run, ratio, vdc, rpm, start)
    n = pr.n
    pr.w = (pr.t - run.tick_t[0] < T_MULTI).astype(float)
    x, sd, r = _solve(pr, pr.x0, np.arange(2 + 2 * n))
    inside = pr.w > 0
    cuts = np.cumsum([0] + [len(y) for _, y, _, _ in pr.legs])
    rms = np.array([np.sqrt(np.mean(r[a:b][inside[a:b]] ** 2)) for a, b in pairwise(cuts)])
    return Fit(
        float(x[0]),
        float(x[1]),
        x[2 : 2 + n],
        x[2 + n :],
        {"kp": sd[0], "kv": sd[1], "td": sd[2 : 2 + n], "gamma": sd[2 + n :]},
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
    """A fit as the parameter vector of indirect inference: [kp, kv (the plant's: kv_eff inverted at the fixed J0), td (s, the leg
    mean: host tick → shaft starts)]. ValueError when the fit is not physical (`physical`)."""
    J, jr = j0(), effective(rig, run)
    kv, td = f.kv * (J + jr) / J, float(f.td.mean())
    physical(f.kp, kv, J, td)
    return np.array([f.kp, kv, td])


class NotConverged(RuntimeError):
    """`indirect` did not solve g = 0 within `tol`: the budget ran out, or no step decreased ‖g‖.
    No θ is returned as a result (#1388)."""


@dataclass(frozen=True)
class Indirect:
    """`indirect`'s result: g = 0 was solved within `tol`, so `theta` is the solution (#1388)."""

    theta: np.ndarray  # [kp, kv, td] at which every component of g is below tol
    fit: Fit  # the measured run's fit (the auxiliary estimator)
    hist: list  # (θ, f(θ), ‖g‖) per simulation, the first at θ̂


def indirect(run, ratio: float, rig: dict, plant, sims: int = 10, tol: float = 1e-3, cap: float = 0.6) -> Indirect:
    """Indirect inference (Gouriéroux, Monfort & Renault 1993): the decoupled fit `fit` (the auxiliary estimator) is biased on the
    simulated machine by a smooth map f, and f(θ_true) = θ̂ exactly when the simulator reproduces the measured run's process. So θ*
    solves g(θ) = f(θ) − θ̂ = 0, θ = (kp, kv, td) at the fixed J0, found by Broyden's good method in scaled coordinates
    u = (log kp, log kv, td / θ̂.td). f ≈ θ + bias, so ∂g/∂u ≈ I: B_0 = I, one simulation per evaluation (`plant(kp, kv, td) -> stream
    Run`, the candidate world). Each step is clipped to `cap` per component and halved while ‖g‖ grows. The cap is 0.6 because
    the first step, −g₀ ≈ 0.35 at the nominal (td 0.33 of it), must stay unclipped: at 0.1 the nominal stalls short of θ (#1293).
    Stops when every component of g is below `tol`, or after `sims` simulations (the first at θ̂). The default, 10, covers the four
    test cases, which solve in 3 to 7 simulations (#1388). A budget that runs out raises NotConverged, which names the next step:
    no θ is returned as a solution.
    -> Indirect: θ of the evaluated point with the smallest max|g| (below tol), the measured run's fit, the history."""
    f_hat = fit(run, ratio)
    th_hat = params(f_hat, rig, run)
    td_s = th_hat[2]

    def to_u(th):
        return np.array([np.log(th[0]), np.log(th[1]), th[2] / td_s])

    def to_th(u):
        return np.array([np.exp(u[0]), np.exp(u[1]), u[2] * td_s])

    u_hat = to_u(th_hat)
    hist: list = []
    gmax: list = []  # max|g| per simulation: the stop test's measure

    def evaluate(u):  # one simulation: g in u coordinates, θ, f(θ)
        th = to_th(u)
        s_run = plant(*th)
        f = params(fit(s_run, ratio), rig, s_run)
        g = to_u(f) - u_hat
        hist.append((th.copy(), f.copy(), float(np.linalg.norm(g))))
        gmax.append(float(np.max(np.abs(g))))
        return g, th

    u = u_hat.copy()
    g, _ = evaluate(u)  # θ_0 = θ̂
    B = np.eye(3)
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
    best = min(range(len(hist)), key=lambda k: gmax[k])
    if gmax[best] >= tol:
        raise NotConverged(
            f"indirect inference did not solve g = 0 within tol {tol:g} in {len(hist)} simulations "
            f"(best max|g| {gmax[best]:.3g}). Raise the default `sims` in ident/servo.py (indirect), or check that the "
            "candidate world reproduces the measured run (#1388)."
        )
    return Indirect(hist[best][0], f_hat, hist)


def main() -> None:
    """The drive's kp, kv and td of one recorded `excite` routine (its tape), by `indirect`; prints one JSON line."""
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("tape", help="the tape of a recorded `excite` routine (docs/bringup.md §3)")
    run = RunLog.from_tape(ap.parse_args().tape, frames=False)
    t0 = run_meta(run.meta)["script_t0"]  # the stream's own time 0: the way home before it is not fitted
    run = run.between(t0, run.tick_t[-1])
    rig, (_, p, j) = json.loads((ASSETS / "rig.json").read_text()), nominal()
    res = indirect(run, drive(rig, j)["ratio"], rig, candidate)
    kp, kv, td = (float(x) for x in res.theta)
    out = {"kp": kp, "kv": kv, "td": td - chain_delay(), "td_fit": td, "td_legs": res.fit.td.tolist(), "j0": j}
    out |= {"rms_motor_rad": float(res.fit.rms.mean()), "iterations": len(res.hist)}
    print(json.dumps(out | {"nominal": {k: p[k] for k in ("kp", "kv", "td")}}))


if __name__ == "__main__":
    main()
