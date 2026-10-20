"""One frontier trial's time series (catching/frontier.py's point and draw): where the ball and plate are.

    uv run python -m catching.trace --ball golf --h 30 --r 0 [--phi 0] [--i 0] [--variant today] [-o design/out/catching]

-> trace-<variant>-<ball>-h<h>-r<r>-<i>.json: the metrics, and every 10 ms: t (from the release), the plate's
pose, the ball's plate-frame position and speed, its gap, Catch's phase.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.sensor import CameraSpec

from .frontier import DURATION, jobs
from .trial import WARMUP, setup
from .variants import VARIANTS

EVERY = 0.01  # s between rows


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ball", default="golf", choices=sorted(BALLS))
    ap.add_argument("--h", type=float, default=30.0)
    ap.add_argument("--r", type=float, default=0.0)
    ap.add_argument("--phi", type=float, default=0.0)
    ap.add_argument("--i", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--variant", default="today", choices=sorted(VARIANTS))
    ap.add_argument("--level-scale", type=float, default=1.0, help="the drawn level error × this (catching/frontier.py)")
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/catching"))
    a = ap.parse_args()
    c = jobs([a.ball], [a.h], [a.r], [a.phi], a.i + 1, a.seed)[a.i]
    c["level"] = [a.level_scale * x for x in c["level"]]
    v = VARIANTS[a.variant]()
    b = BALLS[a.ball]
    truth = replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"])
    cam = v.camera(CameraSpec(latency=c["latency"], noise_px=c["noise_px"], noise_d_px=c["noise_px"]))
    p, runner, catch, _ = setup(a.ball, truth, cam, v.spec, v.flight, c["seed"], tuple(c["level"]), v.catch, v.ext)
    runner.advance(p.t + catch.spec.rise + WARMUP)
    t0, ang = p.t, math.radians(a.phi)
    p.place_ball([a.r * math.cos(ang), a.r * math.sin(ang)], a.h, (0.0, 0.0, 0.0))
    rows, nxt = [], t0
    while p.t < t0 + DURATION:
        runner.step()
        if p.t >= nxt:
            nxt += EVERY
            bs = p.ball_state() if p.placed else None
            rows.append({"t": round(p.t - t0, 4), "pose": np.round(p.pose(), 2).tolist(),
                         "ball": None if bs is None else np.round(bs["pos"], 2).tolist(),
                         "v": None if bs is None else round(float(np.linalg.norm(bs["vel"])), 1),
                         "phase": catch.state(p.t)["phase"],
                         "why": {"low": bool(catch.low), "pending": catch.pending is not None,
                                 "resting": None if catch.path is None or catch.handed else bool(catch._resting(p.t)),
                                 "est": None if catch.flight.x is None else np.round(catch.flight.x, 1).tolist(),
                                 "landed": bool(catch.flight.landed), "seated": catch.seated, "handed": catch.handed, "events": [(e["kind"], round(e["t"] - t0, 3)) for e in catch.events]}})
    a.out.mkdir(parents=True, exist_ok=True)
    lv = f"-lv{a.level_scale:g}" if a.level_scale != 1 else ""
    path = a.out / f"trace-{a.variant}{lv}-{a.ball}-h{a.h:g}-r{a.r:g}-p{a.phi:g}-{a.i}.json"
    path.write_text(json.dumps({"case": c, "rows": rows}, indent=0))
    print(f"-> {path}")


if __name__ == "__main__":
    main()
