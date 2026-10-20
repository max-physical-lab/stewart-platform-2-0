"""Catch's heave stroke: the centre line's z range in the machine's motion space -> motion_space.json home.heave.

    uv run python -m catching.heave   (a step of `npm run space`, after the search; seconds)

The planners move the plate along z only, level, at x = y = 0 (catching/oracle.py), so their range is
the centre line's, not the 6-D extents' z projection (whose 91.9 mm top is a pose with yaw −5.7°: on
the centre line the motion space ends at ~87). Each end is the certified walk's (twin/space.py
segment: the operating error's ball around every pose feasible, space/error.py ERR) from pose 0
straight up and down: writes home.heave = {min, max (mm), err (mm), stop: {min, max}} into the
motion_space.json it walked (same signature, checked before and after). catching/machine.py
z_range reads it; a motion_space.json without it is refused there.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from twin.space import Space, current_signature

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
FAR = 400.0  # mm along ±z from pose 0: past both ends (the extents' z span is ~130)


def walk(space: Space) -> dict:
    """The centre line's z ends from pose 0 (the space ends at the last one)."""
    out: dict[str, Any] = {"stop": {}}
    for side, z in (("min", -FAR), ("max", FAR)):
        space.reset()
        w = space.segment([0, 0, z, 0, 0, 0])
        if w.stop is None:
            raise RuntimeError(f"the centre line walked to z {z:g} without a stop: FAR is not past the {side}")
        if any(abs(w.pose[i]) > 1e-9 for i in (0, 1, 3, 4, 5)):
            raise RuntimeError(f"the walk left the centre line: {w.pose.tolist()}")
        out[side], out["stop"][side] = round(float(w.pose[2]), 3), w.stop["text"]
    out["err"] = space.err["e"] if space.err else 0.0
    return out


def main() -> None:
    data = json.loads(ASSET.read_text())
    signature = data["signature"]
    if current_signature() != signature:
        raise SystemExit(f"{ASSET.name} is of another motion space than the assets' "
                         f"({signature} vs {current_signature()}): run `npm run space`")
    t0 = time.time()
    space = Space()
    try:
        heave = walk(space)
    finally:
        space.close()
    data = json.loads(ASSET.read_text())  # again: written meanwhile?
    if data["signature"] != signature:
        raise SystemExit(f"{ASSET.name} changed while the centre line was walked: run `npm run space`")
    data["home"]["heave"] = heave
    fd, tmp = tempfile.mkstemp(dir=ASSET.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=1, ensure_ascii=False))
        os.chmod(tmp, ASSET.stat().st_mode & 0o777)  # mkstemp's 0600 otherwise
        os.replace(tmp, ASSET)  # readers see the old file or the new one
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"-> {ASSET} home.heave z [{heave['min']}, {heave['max']}] mm (error {heave['err']} mm) in "
          f"{time.time() - t0:.0f} s\n  min: {heave['stop']['min']}\n  max: {heave['stop']['max']}")


if __name__ == "__main__":
    main()
