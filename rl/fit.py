"""Fit the RL model's drive response on the full virtual machine; write design/out/rl/law.json.

The full machine (host/live.py's wiring: clocked drives on the CAN buses, the
G474's F5 timer, USB, the host at 800 Hz; balance/plant.py's fitted SERVO42D
and the closed-chain MuJoCo model) streams full-pose setpoints of the kind a
6-D policy sends (rl/excite.py: held targets inside the action box, rl/region.py,
from jitter to full-box jumps). The platform's response, in crank space, is
fitted as rl/cascade.py's model: the SERVO42D cascade on each crank (speed
reference, current loop under its dq ceiling, the F5 target jump), the cranks
coupled through the crank-space inertia at home (q̈ = M⁻¹(η·N·J0·α − g)), four
shared corrections (extra delay, kp, kv, ceiling; the inertia scale held at 1: BOUNDS) fitted
(differential evolution: the cost has several minima and a discrete delay). The reduced RL model (rl/drivekern.py,
rl/model.py) runs the same equations at its own step (0.104 ms against the fit's 0.1 ms: ~4 % apart).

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

from balance.loop import fit_lag
from balance.plant import MM, Plant
from balance.whatif import set_j0
from host.dynamics import Dynamics
from host.host import Follow, Host, LAG
from host.machine import machine_clocks, wired
from host.rate import RATE
from host.runner import Runner

from . import law as L
from .cascade import CORR, constants, run
from .excite import stream
from .region import box, excite

SAMPLE = 5  # plant steps (DT 1e-4) between recorded samples
APPROACH = 1.0  # s: pose 0 -> home, smoothstep, before the excitation


def pivot(plant) -> np.ndarray:
    """The point (plate frame, mm) a pure tilt turns the plate about without moving a rolling ball's center
    sideways at first: (1 + k)·r above the plate top (I = k·m·r²); the tilt ablation's family (rl/tilt.py)."""
    b = plant.ball
    return np.array([0.0, 0.0, plant.plate_top + (1 + b.k) * b.radius * 1e3])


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
    seq = stream(seed, duration, base, RATE)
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
            "plate": plate, "ratio": float(p.ratio)}


INNER = 5  # drive steps per recorded sample (DT 1e-4)
POSE_SI = np.array([MM, MM, MM, np.pi / 180, np.pi / 180, np.pi / 180])  # pose units (mm, deg) -> SI (m, rad)


def drive_frame(rig: dict, base, j0: float | None = None) -> dict:
    """At `base`: Jq = ∂q/∂x (crank rad per pose SI unit), the crank-space inertia M (drives reflected at rotor j0:
    the bench's when None) and gravity g, the pose-space inertia's diagonal (the plate joints' armature), Σ_j |∂q_j/∂x_i|
    per pose DOF, the gear's efficiency η (the drive's torque reaches the crank as η·N·τ_motor: balance/plant.py)."""
    from balance.params import drive

    dyn = Dynamics(rig)
    m = dyn.model(np.asarray(base, float))
    M = np.array(m["M"])
    if j0 is not None:  # the armature sits on the cranks' own coordinates: M's diagonal moves by its change
        M += np.eye(6) * (drive(rig, j0)["inertia"] - dyn.drive["inertia"])
    J = m["Jq"]
    return {"jq": J.tolist(), "m_q": M.tolist(), "g_q": m["g"].tolist(), "jq_abs_sum": np.abs(J).sum(0).tolist(),
            "inertia": np.diag(J.T @ M @ J).tolist(), "eta": float(dyn.drive["efficiency"])}


def drive_law(fr: dict, mach: dict, gear: float) -> dict:
    """law["drive"] before the fit: the servo at the machine's supply (balance/servo.py), the gear, the rotor, M⁻¹, g."""
    from balance.servo import MACHINE_VDC, RPM, load, with_vdc
    from host.machine import RPM_MAX

    from balance.servo import at_j0

    p, fixed = load()
    q = with_vdc({**p, **(mach["servo"] or {})}, fixed, MACHINE_VDC)
    j0 = fixed["j0"] if mach["j0"] is None else mach["j0"]
    if mach["j0"] is not None:  # the ceilings at the machine's rotor, as the plant's (balance/whatif.py set_j0)
        q = at_j0(q, fixed, j0)
    dw, acc, brk = q["dq"]
    # the speed cap is the F5 speed field the machine sends (host/machine.py wired: RPM_MAX), the servo's cap; the field's
    # range (SPEED_RPM 3000) made the drive 20 % fast in saturation, the fit's kv ×0.48 absorbing it (2026-10-23)
    return {"td": q["td"], "kp": q["kp"], "kv": q["kv"], "vcap": RPM_MAX * RPM, "amax": q["amax"], "dw": dw,
            "acc": acc, "brk": brk, "minv": np.linalg.inv(np.array(fr["m_q"])).tolist(), "g": fr["g_q"],
            "n_gear": gear, "j0": j0, "eta": fr["eta"], "corr": [0.0, 1, 1, 1, 1]}


def simulate(law: dict, y: dict) -> np.ndarray:
    """rl/cascade.py on one run's crank coordinates."""
    c = constants(law)
    return run(y["u"], SAMPLE * 1e-4, c["td"], INNER, c["kp"], c["kv"], c["vcap"], c["amax"], c["dw"], c["acc_t"],
               c["brk_t"], c["minv"], c["g"], c["n_gear"], c["j0"], y["x"][0].copy(), np.empty_like(y["u"]))


BOUNDS = [(0.0, 6e-3), (0.3, 5.0), (0.3, 5.0), (0.3, 5.0)]  # CORR's first four: extra delay (s), kp, kv, ceiling (at 0–3 ms,
# ×3 the delay and ceiling sat at their bounds, 2026-10-22). The inertia scale is held at 1: scaling kv, the ceiling
# and the inertia by one s scales α, its clip and M together, so a trajectory depends on s only through g/s (g is
# ~2.6 % of the torque): a gauge, not physics (box C fit s ≈ 3, A/B/T s ≈ 1). M is the best known of the five (CAD
# masses + the measured J0, the plant's own), so it is the one pinned
DE = {"popsize": 12, "maxiter": 150, "tol": 1e-6, "seed": 0}  # scipy differential_evolution: the cost is discrete in the
# delay (0.1 ms ticks: no finite-difference gradient) and non-smooth with several minima in the rest (saturations):
# local least squares stopped where it began (delay 0, cost 13.6 vs 8.2 on the same runs), multi-starts disagreed
# between seedings (2026-10-22); DE needs no gradient and searches all five at once


PRIOR = 0.05  # ½·PRIOR·Σ log(scale)²: the ceiling and the inertia trade off (torque over inertia is what the runs see;
# unregularized, DE drifted along it to the bounds: ceiling 4.93, inertia 5.0, 2026-10-22); against costs of 7–19


class Cost:
    """½‖residual‖² of the corrections over the runs (a picklable callable: DE's workers)."""

    def __init__(self, law: dict, ys: list[dict]):
        self.law, self.ys = law, ys

    def res(self, th) -> np.ndarray:
        law = {**self.law, "drive": {**self.law["drive"], "corr": [*th, 1.0]}}  # the inertia scale pinned (BOUNDS)
        prior = np.sqrt(PRIOR) * np.log(np.asarray(th[1:], float))
        return np.concatenate([(simulate(law, y) - y["x"]).ravel() for y in self.ys] + [prior])

    def __call__(self, th) -> float:
        r = self.res(th)
        return 0.5 * float(r @ r)


def fit_drive(law: dict, ys: list[dict], workers: int = 1) -> dict:
    """The shared corrections (rl/cascade.py CORR; the inertia scale held at 1, BOUNDS): differential evolution over
    the four, then the three scales polished by least squares at its delay; residual per run (rms of the crank angles
    over their own rms)."""
    from scipy.optimize import differential_evolution

    cost = Cost(law, ys)
    de = differential_evolution(cost, BOUNDS, polish=False, workers=workers,
                                updating="deferred", **DE)  # deferred at any worker count: the law does not depend on it
    td = float(de.x[0])
    ls = least_squares(lambda th: cost.res([td, *th]), de.x[1:], bounds=(BOUNDS[1][0], BOUNDS[1][1]), x_scale=0.1, diff_step=1e-2)
    x = np.r_[td, ls.x, 1.0] if ls.cost < de.fun else np.r_[de.x, 1.0]  # the better of the two
    law["drive"]["corr"] = x.tolist()
    rel = [float(np.sqrt(np.mean((simulate(law, y) - y["x"]) ** 2) / np.mean((y["x"] - y["x"].mean(0)) ** 2))) for y in ys]
    return {"corr": dict(zip(CORR, x.tolist())), "rel_rms": rel, "de_cost": round(float(de.fun), 4),
            "polished_cost": round(float(ls.cost), 4), "de_nfev": int(de.nfev)}


def to_cranks(runs: list[dict], jq: np.ndarray, base) -> list[dict]:
    """The runs in linearized crank coordinates y = Jq·(pose − base) (rad): the reduced model's (rl/model.py)."""
    b = np.asarray(base, float)
    return [{"u": ((r["u"] - b) * POSE_SI) @ jq.T, "x": ((r["x"] - b) * POSE_SI) @ jq.T} for r in runs]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--duration", type=float, default=6.0)
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--servo", type=Path, help="the refit drive (JSON dict for Plant(servo=…))")
    ap.add_argument("--runs", type=Path, help="cache of the recorded runs (npz): read if it exists, else written")
    ap.add_argument("--workers", type=int, default=-1, help="DE's processes (-1: every core)")
    ap.add_argument("-o", type=Path, default=L.LAW)
    a = ap.parse_args(argv)
    mach = L.machine(json.loads(a.servo.read_text()) if a.servo else None)
    t0 = time.time()
    ex = excite()
    settings = {"seeds": a.seeds, "duration": a.duration}
    stamp = L.inputs(mach, a.ball, fit=settings)  # the plant's files, the machine, the ball, this code (record() and its
    # constants included), the region, the seeds and duration
    rec = json.dumps({"inputs": stamp, "excite": ex.tolist()})
    if a.runs and a.runs.exists():  # recorded by this code on this plant, machine, ball, seeds, duration, excitation, or refused
        z = np.load(a.runs, allow_pickle=True)
        if "rec" not in z or str(z["rec"]) != rec:
            raise RuntimeError(f"{a.runs} was recorded under {str(z['rec']) if 'rec' in z else 'no fingerprint'}, now {rec}: "
                               "record afresh (another --runs)")
        runs = list(z["runs"])
    else:
        runs = [record(s, a.duration, mach, a.ball) for s in range(a.seeds)]
        if a.runs:
            np.savez(a.runs, runs=np.array(runs, dtype=object), rec=rec)
    rig = json.loads((L.ASSETS / "rig.json").read_text())
    r0 = runs[0]
    fr = drive_frame(rig, r0["base"], mach["j0"])
    yr = to_cranks(runs, np.array(fr["jq"]), r0["base"])
    drv = {"drive": drive_law(fr, mach, r0["ratio"]), "jq": fr["jq"]}
    report = fit_drive(drv, yr, workers=a.workers)
    law = {"inputs": stamp, "ball": a.ball, "machine": mach, "rate": RATE, "belief_lag": LAG,
           "kf_lag": fit_lag(a.ball, servo=mach["servo"], j0=mach["j0"])["tau"], "cap": r0["cap"], "pivot": r0["c"], "base": r0["base"], "box": box().tolist(), "excite": excite().tolist(),
           **fr, "plate": r0["plate"], "drive": drv["drive"], "drive_fit": report, "seeds": a.seeds, "duration": a.duration,
           "fit_wall_s": round(time.time() - t0, 1)}
    L.save(law, a.o)
    print("drive corrections", {k: round(v, 4) for k, v in report["corr"].items()}, "rel rms per run", np.round(report["rel_rms"], 3))
    print(f"-> {a.o}")


if __name__ == "__main__":
    main()
