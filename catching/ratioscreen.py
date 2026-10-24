"""The ratio lever on the plant (docs/mechanics.md §4): Catch's frontier rows at one arm, with the tracking error.

    SP2_GEAR=20:50,20:80 uv run python -m catching.ratioscreen N10 [--rows vh500p180 …] [--ball golf pingpong]
        [--scale 1] [-j N] [-o design/out/ratio/catch]

The arm is the environment (mech/gear.py SP2_GEAR: the pulleys; host/plan.py SP2_CHATTER: the host budget's chatter
term; balance/servo.py SP2_RPM_MAX: the motor-speed cap), set by the caller so every pool worker starts with it; the
name only labels the output (recorded with the environment it ran in). Rows as docs/catching-frontier.md §2 (level ×
0.0577, the default Catch): throws h 100/300/1000/2000 × r 0/40/80/120 × φ 0/30, n 4 (112 a ball), vh mm/s at ψ°
from the outward radial; drops on frontier.py's grid, n 2 (108 a ball); `--scale k` multiplies n (the confirmation; `--after 1` skips the screen's draws, catching/ratioreport.py merges by key).
Every arm runs the same draws (frontier.py jobs: the seed is the point's and the trial's), so arms pair trial by trial.

Tracking error at the plate, every host tick from the release on: the plate's pose in the plant (Plant.pose) against
the setpoint the host sent last (Host.setpoint), |Δ| at the plate's origin and at the farthest point of a 150 mm ring
(translation + rotation: claude/tilt-guard posecheck --actual's measure; space/error.py ERR, E = 1.5 mm, ρ 150);
kept per trial as 0.02 mm histograms (pooled by catching/ratioreport.py).
Out: <out>/<arm>/frontier-<arm>-<row>.json (catching.compare reads them).
"""

from __future__ import annotations

import argparse
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROWS = {"vh500p180": (500.0, 180.0), "vh1000p180": (1000.0, 180.0), "vh500p90": (500.0, 90.0), "drop": None}
THROW = {"h": [100.0, 300.0, 1000.0, 2000.0], "r": [0.0, 40.0, 80.0, 120.0], "phi": [0.0, 30.0], "n": 4}
LEVEL_SCALE = 0.0577
BIN, BINS = 0.02, 1000  # mm: histogram bins, 0–20 mm (the last: everything past)
ENVS = ("SP2_GEAR", "SP2_CHATTER", "SP2_RPM_MAX")
RING = np.array([[150 * math.cos(a), 150 * math.sin(a), 0.0] for a in np.linspace(0, 2 * math.pi, 12, endpoint=False)]).T
_LAST: list = [None, 0]  # the host's last setpoint, its tick count


def _hook() -> None:
    """Host.tick records its setpoint (once a worker)."""
    import host.host as hh

    if getattr(hh.Host, "_ratio_hooked", False):
        return
    orig = hh.Host.tick

    def tick(self, t, status):
        q = orig(self, t, status)
        _LAST[0], _LAST[1] = self.setpoint.copy(), _LAST[1] + 1
        return q

    hh.Host.tick, hh.Host._ratio_hooked = tick, True  # pyright: ignore[reportAttributeAccessIssue]


def error(a, c) -> tuple[float, float]:
    """mm: |actual − commanded| at the plate's origin, and at the ring's farthest point (poses mm, deg)."""
    from balance.kin import pose_rotation

    d = np.asarray(a[:3], float) - np.asarray(c[:3], float)
    rim = d[:, None] + (pose_rotation(*a[3:]) - pose_rotation(*c[3:])) @ RING
    return float(np.linalg.norm(d)), float(np.linalg.norm(rim, axis=0).max())


def run(c: dict) -> dict:
    from catching.frontier import trial

    _hook()
    _LAST[0], _LAST[1] = None, 0
    seen, hist = [0], np.zeros((2, BINS), np.int64)

    def on_step(p, live, t0):
        if _LAST[0] is None or _LAST[1] == seen[0]:
            return
        seen[0] = _LAST[1]
        for k, e in enumerate(error(p.pose(), _LAST[0])):
            hist[k, min(int(e / BIN), BINS - 1)] += 1

    m = trial(("default", c), on_step)
    top = int(np.flatnonzero(hist.any(0)).max(initial=-1)) + 1
    return {**m, "track": {"bin": BIN, "origin": hist[0, :top].tolist(), "rim": hist[1, :top].tolist()}}


def jobs(row: str, balls, scale: int, after: int = 0) -> list[dict]:
    """The row's draws at `scale`, less those `after` already ran (a confirmation adds to the screen: same keys)."""
    from catching.frontier import H, PHI, R, jobs as fjobs

    if ROWS[row] is None:
        cs, over = fjobs(balls, H, R, PHI, 2 * scale, 0), {}
    else:
        vh, psi = ROWS[row]  # pyright: ignore[reportGeneralTypeIssues]
        cs, over = fjobs(balls, THROW["h"], THROW["r"], THROW["phi"], THROW["n"] * scale, 0), {"vh": vh, "psi": psi}
    skip = (2 if ROWS[row] is None else THROW["n"]) * after
    return [{**c, "level": [LEVEL_SCALE * x for x in c["level"]], "hold": 0.0, "planner": "tick", **over} for c in cs
            if c["i"] >= skip]


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("arm")
    ap.add_argument("--rows", nargs="+", default=list(ROWS), choices=list(ROWS))
    ap.add_argument("--ball", nargs="+", default=["golf", "pingpong"])
    ap.add_argument("--scale", type=int, default=1)
    ap.add_argument("--after", type=int, default=0, help="skip the draws of this scale (already run: the screen's 1)")
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/ratio/catch"))
    a = ap.parse_args()
    env = {k: os.environ.get(k, "") for k in ENVS}
    out = a.out / a.arm
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(a.j) as ex:
        for row in a.rows:
            cs = jobs(row, a.ball, a.scale, a.after)
            trials = list(ex.map(run, cs, chunksize=1))
            path = out / f"frontier-{a.arm}-{row}{'' if a.scale == 1 else f'-x{a.scale}'}.json"
            path.write_text(json.dumps({"variant": a.arm, "row": row, "env": env, "level_scale": LEVEL_SCALE,
                                        "trials": trials}))
            for ball in a.ball:
                ts = [t for t in trials if t["ball"] == ball]
                print(f"{a.arm} {row} {ball}: {sum(not t['lost'] for t in ts)}/{len(ts)} -> {path}", flush=True)


if __name__ == "__main__":
    main()
