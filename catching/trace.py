"""One frontier trial's time series (catching/frontier.py's point and draw): where the ball and plate are.

    uv run python -m catching.trace --ball golf --h 30 --r 0 [--phi 0] [--i 0] [--variant today] [--level-scale 1]
        [--hold 0] [-o design/out/catching]

-> trace-<variant>[-lv<s>]-<ball>-h<h>-r<r>-p<φ>-<i>.json: the trial's metrics and every 10 ms: t (from the
release), the plate's pose, the ball's plate-frame position and speed, its gap, Catch's phase and why. The trial
is catching/frontier.py's own (its builder and draw: told, hold, belief, cameras as the variant has them).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from balance.ball import BALLS

from .frontier import jobs, trial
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
    ap.add_argument("--hold", type=float, default=0.0, help="s the ball is held in view where it starts first")
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/catching"))
    a = ap.parse_args()
    c = jobs([a.ball], [a.h], [a.r], [a.phi], a.i + 1, a.seed)[a.i]
    c = {**c, "level": [a.level_scale * x for x in c["level"]], "hold": a.hold}
    rows, nxt = [], [0.0]

    def row(p, catch, t0: float) -> None:
        if p.t - t0 < nxt[0]:
            return
        nxt[0] += EVERY
        bs = p.ball_state() if p.placed else None
        rows.append({"t": round(p.t - t0, 4), "pose": np.round(p.pose(), 2).tolist(),
                     "ball": None if bs is None else np.round(bs["pos"], 2).tolist(),
                     "v": None if bs is None else round(float(np.linalg.norm(bs["vel"])), 1),
                     "phase": catch.state(p.t)["phase"],
                     "why": {"low": bool(catch.low), "pending": catch.pending is not None,
                             "resting": None if catch.path is None or catch.handed else bool(catch._resting(p.t)),
                             "est": None if catch.flight.x is None else np.round(catch.flight.x, 1).tolist(),
                             "landed": bool(catch.flight.landed), "seated": catch.seated, "handed": catch.handed,
                             "events": [(e["kind"], round(e["t"] - t0, 3)) for e in catch.events]}})

    m = trial((a.variant, c), on_step=row)
    a.out.mkdir(parents=True, exist_ok=True)
    lv = f"-lv{a.level_scale:g}" if a.level_scale != 1 else ""
    path = a.out / f"trace-{a.variant}{lv}-{a.ball}-h{a.h:g}-r{a.r:g}-p{a.phi:g}-{a.i}.json"
    path.write_text(json.dumps({"case": c, "metrics": m, "rows": rows}, indent=0, default=str))
    print(f"-> {path}: lost {m['lost']} {m.get('violated') or ''}")


if __name__ == "__main__":
    main()
