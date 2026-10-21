"""Fit the RL model's drive response on the full virtual machine; write design/out/rl/law.json.

The full machine (host/live.py's wiring: clocked drives on the CAN buses, the
G474's F5 timer, USB, the host at 800 Hz; balance/plant.py's fitted SERVO42D
and the closed-chain MuJoCo model) streams the Balancer's pose family
(rl/tilt.py) driven by band-limited random tilt-rate actions, the way an RL
policy drives it. Per pose DOF the platform's response to its setpoint is
fitted as a second-order system behind a delay,
    ẍ = ω²·(u(t − T) − x) − 2ζω·ẋ,
u the host's setpoint (held between ticks), by least squares on the
recorded pose. The reduced RL model (rl/model.py) is exactly this per DOF:
a plate joint with armature M (the pose-space inertia at home, host/dynamics.py),
a position actuator kp = M·ω², kv = 2ζω·M, fed the setpoint T late.

    uv run python -m rl.fit [--seeds 3] [--duration 6] [--servo refit.json]

`--servo`: the drive a sysid refit describes (ident/validate.py refit_world →
ident/sim.py World: {"servo": Plant(servo=…)'s dict, "j0": kg·m²}, or a bare
servo dict); the machine, the filter's lag (fit_lag) and the law's stamp all
use it (rl/law.py).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from balance.control import pivot
from balance.loop import fit_lag
from balance.plant import MM, Plant
from balance.whatif import set_j0
from host.dynamics import Dynamics
from host.host import Follow, Host, LAG
from host.machine import machine_clocks, wired
from host.rate import RATE
from host.runner import Runner

from . import law as L
from .tilt import LIFT, SLEW, S_MIN, advance, pose

SAMPLE = 5  # plant steps (DT 1e-4) between recorded samples
APPROACH = 1.0  # s: pose 0 -> home, smoothstep, before the excitation
ACTION_TAU = 0.05  # s: the random actions' correlation time (AR(1) at the 100 Hz policy rate)
S_SPAN = (S_MIN, 60.0)  # mm: the ball distances the excitation's θ̈ cap is drawn from (lift·g/max(s, S_MIN):
#   the policy's own range, down to S_MIN where it is loosest)


def excitation(seed: int, duration: float, cap: float, c, base, rate: float = RATE) -> np.ndarray:
    """(ticks, 6) setpoints: the tilt family under random tilt-rate actions (an RL policy's kind of stream)."""
    rng = np.random.default_rng(seed)
    ticks, per = int(duration * rate), int(rate // 100)
    n, w, a = np.zeros(2), np.zeros(2), np.zeros(2)
    rho = np.exp(-0.01 / ACTION_TAU)
    out = np.empty((ticks, 6))
    s = S_SPAN[0]
    for i in range(ticks):
        if i % per == 0:
            a = rho * a + np.sqrt(1 - rho ** 2) * rng.normal(0, 0.8, 2)
        if i % (10 * per) == 0:
            s = float(rng.uniform(*S_SPAN))
        advance(n, w, float(a[0]), float(a[1]), s, 1 / rate, np.sin(np.radians(cap)), SLEW, LIFT, S_MIN)
        out[i] = pose(n, c, base)
    return out


def record(seed: int, duration: float, mach: dict, ball: str = "golf") -> dict:
    """The live machine of `seed` streaming excitation(seed): t, setpoint, pose (sampled every SAMPLE steps), its geometry."""
    rng = np.random.default_rng(seed)
    abs0 = rng.uniform(0, 2 * np.pi, 6)
    clocks, tim = machine_clocks(rng)
    p = Plant(ball, clocks=clocks, abs0=abs0, servo=mach["servo"])
    if mach["j0"] is not None:
        set_j0(p, mach["j0"])
    machine, link = wired(p, tim, rng)
    if p.tilt_cap is None:
        raise RuntimeError(f"no certified tilt cap for {ball}: run `npm run space`")
    cap, c, base = float(p.tilt_cap), pivot(p), np.asarray(p.home, float)
    seq = excitation(seed, duration, cap, c, base)
    host = Host(p.rig, RATE)

    def f(t: float) -> np.ndarray:
        if t < APPROACH:
            s = t / APPROACH
            return base * (s * s * (3 - 2 * s))
        return seq[min(int((t - APPROACH) * RATE), len(seq) - 1)]

    host.mode = Follow(f)
    run = Runner(host, machine, link=link)
    ts, us, xs = [], [], []
    t_end = APPROACH + duration
    while p.t < t_end:
        run.step()
        if p.t > APPROACH and p.s % SAMPLE == 0:
            ts.append(p.t)
            us.append(host.setpoint.copy())
            xs.append(p.pose())

    g = p.m.geom("plate")
    plate = {"center": (p.m.body("plate").pos / MM).tolist(), "radius": float(g.size[0] / MM),
             "half": float(g.size[1] / MM), "z": float(g.pos[2] / MM), "top": float(p.plate_top)}
    return {"t": np.array(ts), "u": np.array(us), "x": np.array(xs), "cap": cap, "c": c.tolist(), "base": base.tolist(),
            "plate": plate}


def respond(u: np.ndarray, dt: float, omega: float, zeta: float, delay: float, x0: float, v0: float = 0.0) -> np.ndarray:
    """x of ẍ = ω²(u(t − delay) − x) − 2ζωẋ on samples dt apart (u held per sample, the delay interpolated), exact per sample."""
    k = delay / dt
    i0 = int(np.floor(k))
    fr = k - i0
    ud = np.concatenate([np.full(i0 + 1, u[0]), u])[: len(u) + 1]
    ud = (1 - fr) * ud[1:] + fr * ud[:-1]  # u(t − delay) on the samples
    A = np.array([[0.0, 1.0], [-omega ** 2, -2 * zeta * omega]])
    from scipy.linalg import expm

    Ad = expm(A * dt)
    Bd = np.linalg.solve(A, (Ad - np.eye(2))) @ np.array([0.0, omega ** 2])
    x = np.empty(len(u))
    s = np.array([x0, v0])
    for i, ui in enumerate(ud):
        x[i] = s[0]
        s = Ad @ s + Bd * ui
    return x


def fit_dof(runs: list[dict], j: int) -> dict:
    """(ω, ζ, delay) of DOF j over every run; residual rms and the signal's rms."""
    dt = SAMPLE * 1e-4

    def resid(th):
        om, ze, de = th
        return np.concatenate([respond(r["u"][:, j], dt, om, ze, de, r["x"][0, j]) - r["x"][:, j] for r in runs])

    sol = least_squares(resid, [400.0, 0.5, 0.003], bounds=([50, 0.05, 0.0], [3000, 3.0, 0.02]), x_scale=[100, 0.1, 0.001])
    sig = np.concatenate([r["x"][:, j] - r["x"][:, j].mean() for r in runs])
    return {"omega": float(sol.x[0]), "zeta": float(sol.x[1]), "delay": float(sol.x[2]),
            "rms": float(np.sqrt(np.mean(sol.fun ** 2))), "signal_rms": float(np.sqrt(np.mean(sig ** 2)))}


def inertia(rig: dict, base) -> tuple[list[float], list[float]]:
    """(diag of the pose-space inertia Jqᵀ·M·Jq at `base` (kg, kg·m²; drives reflected as armature),
    Σ_j |∂q_j/∂x_i| per pose DOF: a crank friction τ seen by DOF i is τ times this (rl/model.py `friction`))."""
    m = Dynamics(rig).model(np.asarray(base, float))
    J = m["Jq"]
    return np.diag(J.T @ m["M"] @ J).tolist(), np.abs(J).sum(0).tolist()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--duration", type=float, default=6.0)
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--servo", type=Path, help="the refit drive (JSON dict for Plant(servo=…))")
    ap.add_argument("-o", type=Path, default=L.LAW)
    a = ap.parse_args(argv)
    mach = L.machine(json.loads(a.servo.read_text()) if a.servo else None)
    t0 = time.time()
    runs = [record(s, a.duration, mach, a.ball) for s in range(a.seeds)]
    dofs = {d: fit_dof(runs, j) for j, d in enumerate(L.DOFS[:5])}
    dofs["yaw"] = {**dofs["roll"], "note": "not excited (yaw 0 in the tilt family): roll's"}
    rig = json.loads((L.ASSETS / "rig.json").read_text())
    r0 = runs[0]
    M, jsum = inertia(rig, r0["base"])
    law = {"inputs": L.inputs(mach, a.ball), "ball": a.ball, "machine": mach, "rate": RATE, "belief_lag": LAG,
           "kf_lag": fit_lag(a.ball, servo=mach["servo"], j0=mach["j0"])["tau"], "cap": r0["cap"], "pivot": r0["c"], "base": r0["base"],
           "inertia": M, "jq_abs_sum": jsum, "plate": r0["plate"], "dofs": dofs, "seeds": a.seeds, "duration": a.duration,
           "fit_wall_s": round(time.time() - t0, 1)}
    L.save(law, a.o)
    for d, v in dofs.items():
        print(f"{d:5s} ω {v['omega']:7.1f}  ζ {v['zeta']:.3f}  delay {v['delay'] * 1e3:.2f} ms  rms {v['rms']:.4f} of {v['signal_rms']:.3f}")
    print(f"-> {a.o}")


if __name__ == "__main__":
    main()
