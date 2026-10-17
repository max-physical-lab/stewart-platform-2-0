"""The balancer over random disturbances, sensors and level errors.

Each trial draws (uniform unless noted; balance/scenarios.py runs it):
- the disturbance: offset (let go at rest, r ≤ 90 mm), flick (a 200–600 mm/s
  kick; it rolls on at 1/(1+k) of that),
  push (300–800 mm/s² for 0.2–0.8 s), drop (10–40 mm high, ≤ 200 mm/s
  across, r ≤ 60 mm), any direction;
- the ball: golf or ping-pong;
- the camera: latency 10–40 ms, noise 0.2–1.0 px (both ASSUMED today);
- the hidden level error: roll and pitch each within ±LEVEL deg.
A trial succeeds when the ball stays on the plate and settles (scenarios.py).

    uv run python -m balance.montecarlo [-n 200] [--seed 0] [-j 5] [-o design/out/balance]
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .scenarios import ROOT, run
from .sensor import CameraSpec

LEVEL = 1.5  # deg
KINDS = ("offset", "flick", "push", "drop")
# The drops drawn (and so verified): within r mm of the center, height mm above
# the plate, each sideways velocity component within ±v_axis mm/s (|v| ≤ 200).
# A host that offers aimed drops bounds them by this (the disc |v| ≤ v_axis).
DROP = {"r": 60.0, "height": (10.0, 40.0), "v_axis": 200.0 / np.sqrt(2)}


def draw(rng: np.random.Generator) -> tuple[dict, str, CameraSpec]:
    kind = KINDS[rng.integers(len(KINDS))]
    angle = float(rng.uniform(0, 360))
    case = {"kind": kind, "angle": angle, "level": rng.uniform(-LEVEL, LEVEL, 2).round(3).tolist()}
    u = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
    if kind == "offset":
        case["xy"] = (u * 90 * np.sqrt(rng.uniform())).round(2).tolist()
    elif kind == "flick":
        case["speed"] = float(rng.uniform(200, 600))
    elif kind == "push":
        case["accel"], case["hold"] = float(rng.uniform(300, 800)), float(rng.uniform(0.2, 0.8))
    else:
        case["xy"] = (u * DROP["r"] * np.sqrt(rng.uniform())).round(2).tolist()
        case["height"] = float(rng.uniform(*DROP["height"]))
        case["v"] = (rng.uniform(-1, 1, 2) * DROP["v_axis"]).round(1).tolist()
    ball = ("golf", "pingpong")[rng.integers(2)]
    cam = CameraSpec(latency=float(rng.uniform(0.010, 0.040)), noise_px=float(rng.uniform(0.2, 1.0)))
    return case, ball, cam


def _f(x) -> str:
    return "  —  " if x is None else f"{x:.2f}"


def trial(args) -> dict:
    i, case, ball, cam = args
    m, _ = run(case, ball, camera=cam, seed=i)
    return {"i": i, "case": case, "ball": ball, "latency": cam.latency, "noise_px": cam.noise_px, **m}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", type=int, default=5, help="worker processes")
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "design" / "out" / "balance")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    jobs = [(i, *draw(rng)) for i in range(args.n)]
    with ProcessPoolExecutor(args.j) as ex:
        trials = list(ex.map(trial, jobs))
    ok = [t for t in trials if not t["lost"] and t["settle"] is not None]
    summary = {}
    for kind in KINDS:
        ts = [t for t in trials if t["case"]["kind"] == kind]
        st = [t["settle"] for t in ok if t["case"]["kind"] == kind]
        summary[kind] = {"n": len(ts), "ok": len(st), "lost": sum(t["lost"] for t in ts),
                         "settle_median": float(np.median(st)) if st else None,
                         "settle_p90": float(np.percentile(st, 90)) if st else None}
        s = summary[kind]
        print(f"{kind:7} {s['ok']:3}/{s['n']:3} settle  lost {s['lost']}  "
              f"median {_f(s['settle_median'])} s  p90 {_f(s['settle_p90'])} s")
    res = {"n": args.n, "seed": args.seed, "summary": summary, "trials": trials}
    (args.out / "montecarlo.json").write_text(json.dumps(res))
    from .plots import montecarlo_figure
    montecarlo_figure(res, args.out)
    print(f"{len(ok)}/{args.n} succeed -> {args.out}")


if __name__ == "__main__":
    main()
