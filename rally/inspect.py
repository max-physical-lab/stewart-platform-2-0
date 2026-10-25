"""One rally of the bench (rally/bench.py's draws for `seed`), the host kept: per hit its incoming estimate's error and
the next contact, the learners' ends against the truth (the mount's tilt, the frame noise, the landing's bias, the wall).

    sh tools/lane.sh -m 1.4 1 uv run python -m rally.inspect 2005 12 [--planner tick] [k=v …]

k=v: a RallySpec field, or a stress override (rally/draw.py OVER: px, cam_deg, wall_deg).
"""

from __future__ import annotations

import argparse
from dataclasses import fields, replace

import numpy as np

from balance.wall import Wall
from host.rallier import RSPEC, RallySpec

from . import draw, trial
from .bench import AZ, D, H
from .orbit import Setup


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", type=int)
    ap.add_argument("hits", type=int)
    ap.add_argument("kv", nargs="*")
    ap.add_argument("--planner", default="tick")
    a = ap.parse_args()
    types = {f.name: f.type for f in fields(RallySpec)}
    spec, over = {}, {}
    for it in a.kv:
        k, v = it.split("=", 1)
        if k in draw.OVER:
            over[k] = float(v)
        else:
            spec[k] = bool(float(v)) if types[k] in (bool, "bool") else float(v)
    wall = Wall(distance=D, azimuth=AZ)
    truth, cam, level, tw, serve = draw.ball_camera(a.seed, {}, wall)
    tw, world = draw.machine(a.seed, {}, tw, True)
    cam, tw, world = draw.over(a.seed, over, cam, tw, world, wall)
    out, _ = trial.run(Setup(wall, H), truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=a.seed,
                       level=level, serve_xy=serve, max_hits=a.hits, planner=a.planner, world=world)
    print(f"{out['hits']} hits, {out['end']}; px {cam.noise_px:.2f}; unseeded {out['unseeded']} phantom {out['phantom']} "
          f"inflated {out.get('inflated')} snapped {out.get('snapped')}")
    for j, h in enumerate(out["per_hit"]):
        e = h.get("est") or {}
        nx = None if h["next"] is None else [round(v) for v in h["next"]]
        print(j, " ".join(f"{k} {e[k]:5.0f}" for k in ("vn", "vl", "vz", "cn", "cl") if k in e), "next", nx)
    rng = np.random.default_rng([a.seed, 11])  # catching/worlderr.py apply's draws: the camera's turn
    rng.standard_normal(6)
    rng.standard_normal(3)
    u = rng.standard_normal(3)
    print("tilt deg", np.round(out.get("tilt_deg") or [0, 0, 0], 3), "the host sees", np.round(-world.cam_deg * u, 3))
    print("noise", out.get("noise"), "bias", out.get("bias"), "wall: true", [round(x, 4) for x in out.get("wall", [])]
          if "wall" in out else tw.distance, "learned off", round(out["wall_hat"], 1), "obs", len(out["wall_obs"]),
          "e_w", round(out["ew_hat"], 3), "true", round(tw.e, 3))


if __name__ == "__main__":
    main()
