"""The balancer against disturbances: one trial, its metrics, the named set.

Every trial: a fresh plant, the hidden level error set (`level`, deg, roll
and pitch: an encoder zero error, host/machine.py), the host balancing
(evals/loop.py: camera, filter, balancer control/balancer.py) about home
(motion_space.json, as the live machine: moved there from pose 0 first) with
the ball's certified tilt cap (min(spec, Plant.tilt_cap)), WARMUP s there
with no ball, then the ball and the disturbance. Disturbances (mm, s; directions in the plate frame at the start):
- offset: let go at rest at `xy`;
- flick: centered, then a kick of `speed` mm/s along `angle` deg at 0.5 s
  (no spin: the ball slides, then rolls on at speed/(1+k));
- push: centered, then a horizontal force, fixed in the world (a finger), on
  the ball's center from 0.5 s for `hold` s, sized to roll it at `accel`
  mm/s² on a level plate, F = m(1+k)·accel;
- drop: from `height` above the plate at `xy`, moving at `v` (mm/s);
- level: centered, nothing else (the level error alone).

Metrics, from the disturbance on: `settle` s until the ball stays on the
plate (gap < LANDED_MM) and within SETTLE_MM of the target to the end, at
least DWELL s (None: never), `max_r` mm, `final_rms` mm over the
last 0.5 s, `peak_tilt` deg commanded, `hop` mm the largest gap under the
ball once it has landed, `lost` (off the plate at the end: a ball that falls
stays fallen).

    uv run python -m evals.scenarios [-o design/out/balance]
"""

from __future__ import annotations

import argparse
import json
import math
import threading
from dataclasses import replace
from pathlib import Path

import numpy as np

from space.scene import stamp

from plant.ball import BALLS
from plant.camera import Camera
from control.balancer import Balancer, ControlSpec, pivot
from control.estimator import KFSpec
from evals.loop import Trial, fit_lag
from evals.perturb import Perturb, apply_plant, host_camera, tilt_cap, truth_ball
from plant.plant import Plant
from plant.sensor import CameraSpec
from evals.settle import SETTLE_MM  # re-exported: the landing band's one definition is evals/settle.py
from evals.whatif import set_j0

ROOT = Path(__file__).resolve().parent.parent
LANDED_MM = 0.5  # gap under the ball: still bouncing above it
DWELL = 0.5  # s settled before the run ends
# The drops the Monte Carlo draws (evals/montecarlo.py, drop_case), and so
# verifies: within r mm of the center, height mm above the plate, each
# sideways velocity component within ±v/√2 mm/s (DROP_V: host/pitch.py's
# `verified` label is this square).
DROP = {"r": 60.0, "height": (10.0, 40.0), "v": 200.0}
DROP_V = DROP["v"] / math.sqrt(2)  # mm/s, per component


def drop_case(rng: np.random.Generator, u: np.ndarray) -> dict:
    """One of the drops the Monte Carlo verifies, toward unit u (2,) from the center: {xy, height, v} (plate mm,
    mm, mm/s; unrounded: evals/montecarlo.py rounds its cases, the live session's dice (host/world.py) not)."""
    return {"xy": u * DROP["r"] * np.sqrt(rng.uniform()), "height": float(rng.uniform(*DROP["height"])),
            "v": rng.uniform(-1, 1, 2) * DROP["v"] / np.sqrt(2)}
WARMUP = 0.3  # s at home before the ball
DURATION = 3.0
LAND = 0.3  # s after a drop before hops count

NAMED = {
    "offset": {"kind": "offset", "xy": [60, -40]},
    "flick": {"kind": "flick", "speed": 400, "angle": 30},
    "push": {"kind": "push", "accel": 600, "angle": 120, "hold": 0.5},
    "drop": {"kind": "drop", "xy": [30, 20], "height": 30, "v": [150, -80]},
    "level": {"kind": "level", "level": [1.5, -1.0]},
}

_LAG: dict[tuple, float] = {}  # (ball, the build products' stamp, the drive) -> tau: a rebuilt stewart.xml or a refit drive is fitted anew
_LAG_LOCK = threading.Lock()  # the live session's thread and the /api/ runs' fit concurrently


def lag(ball: str, servo: dict | None = None, j0: float | None = None) -> float:
    built = stamp()  # before the plant reads stewart.xml
    key = (ball, built, json.dumps(servo, sort_keys=True), j0)
    with _LAG_LOCK:  # one fit per (ball, build, drive), whoever asks
        tau = _LAG.get(key)
        if tau is None:
            tau = _LAG[key] = fit_lag(ball, servo=servo, j0=j0)["tau"]
            for k in [k for k in _LAG if k[1] != built]:
                del _LAG[k]  # an older build's: never asked again
    return tau


def run(case: dict, ball: str = "golf", camera: CameraSpec | None = None, kf: KFSpec = KFSpec(),
        control: ControlSpec = ControlSpec(), seed: int = 0, duration: float = DURATION,
        belief: str = "lagged", perturb: Perturb | None = None, policy=None, servo: dict | None = None,
        j0: float | None = None) -> tuple[dict, dict]:
    """One trial: (metrics, log). `policy`: (nominal ball, plant, control) -> the host's Balance policy
    (host/modes.py Policy; e.g. rl/policy.py RLPose); None: the Balancer of `control`. `servo`, `j0`: a refit
    machine's drive (ident/sim.py World's), the host's filter lag fitted on it."""
    pt = perturb or Perturb()  # the truth off the nominal the host plans with (evals/perturb.py)
    nominal = BALLS[ball]
    truth = truth_ball(nominal, pt)
    p = Plant(truth, servo=servo)
    if j0 is not None:
        set_j0(p, j0)
    apply_plant(p, pt)
    cap = tilt_cap(p, nominal)
    control = replace(control, tilt_max=control.tilt_max if cap is None else min(control.tilt_max, cap))  # certified at home, per ball
    camera = replace(CameraSpec() if camera is None else camera, stamp=pt.stamp_ms * 1e-3)
    law = Balancer(nominal.k, pivot(p), control) if policy is None else policy(nominal, p, control)
    trial = Trial(p, law, camera=camera, kf=kf, lag=lag(ball, servo, j0),
                  seed=seed, level=tuple(case.get("level", (0.0, 0.0))), base=tuple(p.home), belief=belief,
                  host_ball=nominal, host_cam=host_camera(Camera(p.rig), pt) if pt.cam_mm or pt.cam_deg else None)
    attach = getattr(law, "attach", None)
    if attach is not None:  # a policy that reads the host's frames itself (rl/policy.py RLPose)
        attach(trial.mode)
    trial.run(trial.t_base - p.t + WARMUP)  # no ball yet: home, then held there
    kind, t0 = case["kind"], p.t
    start = 0.0
    if kind == "offset":
        p.place_ball(case["xy"])
    elif kind == "drop":
        p.place_ball(case["xy"], case["height"], [*case["v"], 0])
    else:
        p.place_ball((0, 0))
    u = np.array([np.cos(np.radians(case.get("angle", 0))), np.sin(np.radians(case.get("angle", 0)))])
    if kind == "flick":
        start = 0.5
        trial.runner.at(t0 + start, lambda q: q.kick(case["speed"] * u))
    elif kind == "push":
        start = 0.5
        R, _ = p.plate_frame()
        d = R @ [*u, 0]
        d[2] = 0  # horizontal, along the plate's start direction
        force = truth.mass * (1 + truth.k) * case["accel"] * 1e-3 * d / np.linalg.norm(d)
        trial.runner.at(t0 + start, lambda q: q.push.__setitem__(slice(None), force))
        trial.runner.at(t0 + start + case["hold"], lambda q: q.push.__setitem__(slice(None), 0.0))
    log = trial.run(duration)
    log["t"], log["t0"] = log["t"] - t0, t0
    return metrics(log, p, start, landing=LAND if kind == "drop" else 0.0, target=control.target), log


def metrics(log: dict, p: Plant, start: float, landing: float = 0.0, target=(0.0, 0.0)) -> dict:
    t = log["t"]
    r = np.hypot(*(log["pos"] - np.asarray(target)).T)
    after = t >= start
    out = np.where(after & ((r > SETTLE_MM) | (log["gap"] > LANDED_MM)))[0]
    settle = 0.0 if not len(out) else float(t[out[-1] + 1] - start) if out[-1] < len(t) - 1 else None
    if settle is not None and start + settle > t[-1] - DWELL:
        settle = None
    edge = p.m.geom("plate").size[0] * 1e3
    lost = bool(np.hypot(*log["pos"][-1]) > edge or log["gap"][-1] < -5)
    tilt = np.hypot(log["cmd"][:, 3], log["cmd"][:, 4])
    last = t >= t[-1] - 0.5
    return {"settle": settle, "max_r": float(r[after].max()), "final_rms": float(np.sqrt(np.mean(r[last] ** 2))),
            "peak_tilt": float(tilt[after].max()), "hop": float(log["gap"][t >= start + landing].max()),
            "lost": lost}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "design" / "out" / "balance")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    res = {}
    for ball in ("golf", "pingpong"):
        for name, case in NAMED.items():
            m, log = run(case, ball, seed=1)
            res[f"{ball}/{name}"] = {"case": case, **m, "target": list(ControlSpec().target), "trace": {
                "t": log["t"][::2].tolist(), "pos": log["pos"][::2].tolist(), "est": log["est_pos"][::2].tolist(),
                "tilt": log["cmd"][::2, 3:5].tolist(), "gap": log["gap"][::2].tolist()}}
            s = "never" if m["settle"] is None else f"{m['settle']:.2f} s"
            print(f"{ball:9}{name:7} settle {s:>7}  max r {m['max_r']:5.1f} mm  final {m['final_rms']:.2f} mm  "
                  f"tilt ≤ {m['peak_tilt']:4.1f}°  hop {m['hop']:.2f} mm{'  LOST' if m['lost'] else ''}")
    (args.out / "scenarios.json").write_text(json.dumps(res))
    from evals.plots import scenario_figure
    scenario_figure(res, args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
