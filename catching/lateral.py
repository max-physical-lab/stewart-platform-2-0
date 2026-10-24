"""Catch's lateral reach: how far the level plate may slide sideways at each height -> motion_space.json home.lateral.

    uv run python -m catching.lateral [-j N]   (a step of `npm run space`, after catching.heave; ~30 s at 16 processes)

An intercept moves the level plate under the ball (pose x, y at the plan's z; catching/intercept.py, catching/slide.py).
At every Z_STEP of the centre line's range (home.heave) and every A_STEP of azimuth, the certified walk
(twin/space.py segment: the operating error's ball around every pose feasible) from (0, 0, z) straight
out along the azimuth at constant z stops at the wall: home.lateral = {z: [...], az: [...] (deg),
r: [[...]] (mm, per z per azimuth), err, stops: {kind: count}}. The table certifies those rays; the
planner's polygon between them and between heights is the conservative interpolation
(catching/slide.py reach: the smaller neighbour, less a margin), its paths checked
against the cranks' IK and rate along the way (catching/slide.py _ok).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from space.cores import count, workers
from twin.space import Space, current_signature

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
Z_STEP = 5.0  # mm
A_STEP = 15.0  # deg
FAR = 400.0  # mm out along each ray: past every wall (the x, y extents are ±125–133)


def rays(z: float, azimuths: list[float]) -> list[tuple[float, str]]:
    """(r, stop) along each azimuth at height z, from the centre line."""
    space = Space()
    try:
        out = []
        for a in azimuths:
            space.reset()
            w0 = space.segment([0, 0, z, 0, 0, 0])
            if w0.stop is not None:
                raise RuntimeError(f"the centre line stops below z {z}: {w0.stop['text']}")
            to = [FAR * math.cos(math.radians(a)), FAR * math.sin(math.radians(a)), z, 0, 0, 0]
            w = space.segment(to)
            if w.stop is None:
                raise RuntimeError(f"the ray at z {z}, {a}° walked {FAR} mm without a stop")
            out.append((round(float(np.hypot(*w.pose[:2])), 3), w.stop["text"]))
        return out
    finally:
        space.close()


def table(heave: dict, j: int) -> dict:
    lo, hi = heave["min"], heave["max"]
    zs = [float(z) for z in np.arange(math.ceil(lo / Z_STEP) * Z_STEP, hi, Z_STEP)]
    azs = [float(a) for a in np.arange(0.0, 360.0, A_STEP)]
    with ProcessPoolExecutor(j) as ex:
        got = list(ex.map(rays, zs, [azs] * len(zs)))
    stops = Counter(" ".join(s.split()[:2]) for row in got for _, s in row)
    return {"z": zs, "az": azs, "r": [[r for r, _ in row] for row in got], "err": heave["err"],
            "stops": dict(stops.most_common())}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="processes (default: space/cores.py)")
    a = ap.parse_args()
    data = json.loads(ASSET.read_text())
    signature = data["signature"]
    if current_signature() != signature or "heave" not in data["home"]:
        raise SystemExit(f"{ASSET.name}: another motion space than the assets', or no home.heave: "
                         f"run `npm run space`")
    t0 = time.time()
    lateral = table(data["home"]["heave"], a.j or workers())
    data = json.loads(ASSET.read_text())  # again: written meanwhile?
    if data["signature"] != signature:
        raise SystemExit(f"{ASSET.name} changed while the rays were walked: run `npm run space`")
    data["home"]["lateral"] = lateral
    data["home"].pop("tilt", None)  # (certified on the old grid: catching/tiltcap.py refuses it anyway; rerun catching.tiltreach)
    fd, tmp = tempfile.mkstemp(dir=ASSET.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=1, ensure_ascii=False))
        os.chmod(tmp, ASSET.stat().st_mode & 0o777)
        os.replace(tmp, ASSET)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    r = np.array(lateral["r"])
    print(f"-> {ASSET} home.lateral: {len(lateral['z'])} heights × {len(lateral['az'])} azimuths in "
          f"{time.time() - t0:.0f} s; r min per z: {dict(zip(lateral['z'], r.min(1).round(1).tolist()))}; "
          f"stops {lateral['stops']}")


if __name__ == "__main__":
    main()
