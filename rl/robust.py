"""The trained actor at the edges of its domain randomization, one parameter at a time, against the LQR law.

Env sweep (cheap): every DR range collapsed to its nominal point, then one
parameter pinned at an edge of its range (rl/dr.py DRSpec); the actor and
the LQR law (rl/baselines.py) each over the same episodes (levels at d = 0.5).
VM sweep (--vm): the edges the full machine can impose (balance/perturb.py
fields, montecarlo's latency, noise and level ranges), the actor vs the
Balancer on the same golf draws (rl/evaluate.py), a few draws per edge.

    SP2_LOCAL=1 sh tools/lane.sh 6 uv run python -m rl.robust --actor design/out/rl/run/actor.json [--vm -n 24 -j 6]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from balance.montecarlo import draw
from balance.perturb import Perturb

from . import law as L
from .baselines import LQR, evaluate
from .dr import DRSpec
from .env import PoseEnv
from .evaluate import _init, _ok, trial
from .policy import Actor
from .pool import pool
from .teacher import Fixed

POINT = DRSpec(latency_ms=(25.0, 25.0), noise_px=(0.3, 0.3), level_deg=0.0, stamp_ms=0.0, kp=0.0, kv=0.0, ceiling=0.0, delay_ms=0.0,
               delay_leg_ms=0.0, inertia=0.0, ball_mass=0.0, ball_k=0.0, mu=(1.0, 1.0), roll=(1.0, 1.0), cd=(1.0, 1.0),
               restitution=(1.0, 1.0), spin=(1.0, 1.0), cam_mm=0.0, cam_deg=0.0, drop=0.0, pool=8)
EDGES = {  # name: DRSpec fields at the edge (2σ for the Gaussian rows, the bound for the uniform ones)
    "nominal": {},
    "latency 10 ms": {"latency_ms": (10.0, 10.0)}, "latency 40 ms": {"latency_ms": (40.0, 40.0)},
    "noise 1 px": {"noise_px": (1.0, 1.0)}, "level 1.5°": {"level_deg": 1.5}, "stamp ±1 ms": {"stamp_ms": 1.0},
    "kp ±10 %": {"kp": 0.05}, "kv ±8 %": {"kv": 0.04}, "ceiling ±10 %": {"ceiling": 0.05},
    "delay ±0.3 ms": {"delay_ms": 0.15, "delay_leg_ms": 0.1},
    "inertia ±10 %": {"inertia": 0.1}, "μ ×0.5": {"mu": (0.5, 0.5)}, "μ ×1.5": {"mu": (1.5, 1.5)},
    "roll ×2": {"roll": (2.0, 2.0)}, "Cd ×1.3": {"cd": (1.3, 1.3)}, "e ×0.875": {"restitution": (0.875, 0.875)},
    "camera ±0.5 mm": {"cam_mm": 0.5}, "drop 2 %": {"drop": 0.02},
}
VM_EDGES = {  # name: (Perturb fields, montecarlo ranges)
    "nominal": ({}, {}), "kp ×0.9": ({"kp": 0.9}, {}), "kp ×1.1": ({"kp": 1.1}, {}), "kv ×0.92": ({"kv": 0.92}, {}),
    "td ×1.37": ({"td": 1.37}, {}), "j0 ×1.1": ({"j0": 1.1}, {}), "ball k ×1.1": ({"ball_k": 1.1}, {}),
    "roll ×2": ({"roll": 2.0}, {}), "camera +0.5 mm": ({"cam_mm": 0.5}, {}), "camera 0.2°": ({"cam_deg": 0.2}, {}),
    "stamp +1 ms": ({"stamp_ms": 1.0}, {}), "latency 40 ms": ({}, {"latency": (40.0, 40.0)}), "noise 1 px": ({}, {"noise": (1.0, 1.0)}),
}


def env_sweep(actor: Actor, law: dict, episodes: int, threads: int) -> dict:
    out = {}
    for name, f in EDGES.items():
        spec = replace(POINT, **f)
        row = {}
        for who in ("rl", "lqr"):
            env = PoseEnv(num_envs=64, law=law, dr=spec, seed=5, nthread=threads, teacher=Fixed(0.5),
                          **(actor.env_kw() if who == "rl" else {}))  # the env the actor was trained in
            row[who] = evaluate(env, actor if who == "rl" else LQR(env), episodes, seed=99)
        out[name] = row
        for who in row:
            row[who].pop("rows")
        print(f"{name:20s} RL survival {row['rl']['survival']:.3f} margin {row['rl']['margin_mean']:6.1f}"
              f" | LQR survival {row['lqr']['survival']:.3f} margin {row['lqr']['margin_mean']:6.1f}", flush=True)
    return out


def _vm_trial(args):
    i, case, ball, cam, pt = args
    return trial((i, case, ball, cam), perturb=pt)


def vm_sweep(actor_path: Path, law: dict, n: int, j: int) -> dict:
    out = {}
    for name, (pf, rng_kw) in VM_EDGES.items():
        rng = np.random.default_rng(0)
        lat = rng_kw.get("latency", (10.0, 40.0))
        noise = rng_kw.get("noise", (0.2, 1.0))
        jobs = [(i, *d, Perturb(**pf)) for i in range(4 * n) if (d := draw(rng, lat, noise))[1] == "golf"][:n]
        with pool(j, _init, (str(actor_path), law.get("machine"))) as ex:
            ts = list(ex.map(_vm_trial, jobs))
        row: dict = {w: {"ok": sum(_ok(t[w]) for t in ts), "lost": sum(bool(t[w]["lost"]) for t in ts),
                   "final_rms_median": float(np.median([t[w]["final_rms"] for t in ts]))} for w in ("lqr", "rl")}
        row["n"] = len(ts)
        out[name] = row
        print(f"{name:16s} n {len(ts)}  RL ok {row['rl']['ok']} lost {row['rl']['lost']} rms {row['rl']['final_rms_median']:.2f}"
              f" | LQR ok {row['lqr']['ok']} lost {row['lqr']['lost']} rms {row['lqr']['final_rms_median']:.2f}", flush=True)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--actor", type=Path, required=True)
    ap.add_argument("--episodes", type=int, default=256)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--vm", action="store_true")
    ap.add_argument("-n", type=int, default=24, help="golf draws per VM edge")
    ap.add_argument("-j", type=int, default=6)
    a = ap.parse_args(argv)
    law = L.load()
    actor = Actor.load(a.actor).check(law)
    res = {"actor": str(a.actor), "env": env_sweep(actor, law, a.episodes, a.threads)}
    if a.vm:
        res["vm"] = vm_sweep(a.actor, law, a.n, a.j)
    (a.actor.parent / "robust.json").write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()

