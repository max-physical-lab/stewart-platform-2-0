"""How much of the frontier's loss a plate riding along with the ball could reach: the ball's sideways speed at its
touches (catching/trial.py touches), by how each trial ended.

    uv run python -m catching.tangent <frontier-*.json | directory …> [--v 50 100 200]

Per variant and ball, the trials split by fate: caught; lost to a drive limit; off the plate (or no contact) with no
landing (while bouncing), after landing but before the hand-off, after the hand-off. For each: how many had the ball
moving sideways at least V mm/s (world: what riding along matches) at its 2nd or 3rd touch, and at its landing (the
first contact after the last flight the planner would plan). A frictionless bounce keeps the world sideways speed
whatever the plate does: riding along cannot take it out of a bouncing ball, only lengthen the time to stop a landed
one (a plate moving with it, then braking, besides Balance's tilt); off-plate losses after landing with a fast
landing are its upper bound. Also the first touch's slip vr (the ball falls straight down: what moves sideways is the
plate's surface, its slide or steer's tilt rate, which friction turns into spin).
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from .compare import load

FATES = ("caught", "limit", "off: bouncing", "off: landed", "off: handed")


def fate(t: dict) -> str:
    if not t["lost"]:
        return "caught"
    if t.get("violated"):
        return "limit"
    if t.get("handed_at") is not None:
        return "off: handed"
    return "off: landed" if t.get("landing") is not None else "off: bouncing"


def speeds(t: dict) -> tuple[float, float]:
    """(max world sideways speed at touches 2–3, at the landing touch) mm/s (0 without them)."""
    ts = t.get("touch") or []
    mid = max((x["vw"] for x in ts[1:3] if x["vw"] == x["vw"]), default=0.0)
    land = t.get("landing")
    at = [x["vw"] for x in ts if land is not None and abs(x["t"] - land) < 2e-3]
    return mid, at[0] if at and at[0] == at[0] else 0.0


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--v", type=float, nargs="+", default=[50.0, 100.0, 200.0])
    a = ap.parse_args()
    for variant, trials in load(a.paths).items():
        for ball in sorted({t["ball"] for t in trials}):
            ts = [t for t in trials if t["ball"] == ball and "touch" in t]
            if not ts:
                print(f"{variant} {ball}: no touch records (catching/trial.py touches: re-run)")
                continue
            print(f"\n{variant} {ball} ({len(ts)} trials): fate n | 2nd/3rd touch ≥ V | landing ≥ V   (V = {a.v} mm/s)")
            by = Counter(fate(t) for t in ts)
            for f in FATES:
                g = [speeds(t) for t in ts if fate(t) == f]
                mid = " ".join(f"{sum(m >= v for m, _ in g):3d}" for v in a.v)
                land = " ".join(f"{sum(s >= v for _, s in g):3d}" for v in a.v)
                print(f"  {f:14} {by[f]:4d} | {mid} | {land}")
            first = np.array([t["touch"][0]["vr"] for t in ts if t["touch"] and t["touch"][0]["vr"] == t["touch"][0]["vr"]])
            if first.size:  # the plate's own sideways surface motion at the first touch (the ball falls straight)
                print(f"  1st touch slip vr: median {np.median(first):.0f}, p90 {np.percentile(first, 90):.0f} mm/s; "
                      + ", ".join(f"≥ {v:g}: {int((first >= v).sum())}" for v in a.v))


if __name__ == "__main__":
    main()
