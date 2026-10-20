"""Wide-angle rim layouts against the 45° inward ring (design/extcam_layout.py: same proxy, same J weights).

    sh tools/lane.sh 16 uv run python -m design.extcam_fish [--stages 12]   -> design/out/extcam/fish.{json,md}

1. Fisheye (equidistant, balance/extfish.py) of 160° and 180° (also 200° at a few elevations) along the sensor's long side,
   at elevation 60, 75, 80, 90 (zenith), 95, 100, 105, 110, 120° (> 90: leaning out), in both modes (1280×960@120 and
   320×240@480), landscape and portrait, in two families: `all3` (the same elevation on the three cameras, at az0 0 or 30°) and
   `one-out` (one camera at that elevation at the pitcher's azimuth `OUT_AZ`, the other two straight up).
2. (stage 2) A mixed pinhole rim: two inward cameras at 45° and one outward at 110–150° at the pitcher's azimuth or off it; three
   inward + one outward (four cameras); four inward as the control.
Reported (docs/hardware/extcam.md): J and J_eq (Catch's throws and Return's INCOMING each half), L, F100, near (last 100 mm seen
by ≥ 2), tilt, touch σ, the lead (ms) of each Return throw, triangulation σ at 300 and 1000 mm, the ball's pixels at 1 and 3 m, the
blind height over the plate center.
"""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace

from balance.extcam import EXT3, RIM_PRESETS, rim

from .extcam_fishmetrics import extras
from .extcam_fishrep import detail, report
from .extcam_layout import OUT, Layout, evaluate, flags
from .extcam_sim import jsonable

OUT_AZ = 0.0  # deg: where Return's INCOMING throws come from, in the plate frame (returning/reach.py: azimuth 0, +x)
BEST = Layout.of("ext3_best")
ELEVS = (60.0, 75.0, 80.0, 90.0, 95.0, 100.0, 105.0, 110.0, 120.0)
MODES = ("320x240@480", "1280x960@120")


def job(lay: Layout, rig=None) -> dict:
    rig = rig or lay.rig()
    return {"layout": asdict(lay), "label": lay.label(), **evaluate(lay, rig=rig), **flags(rig, lay), "extras": extras(rig, lay.mode)}


def sweep() -> list[Layout]:
    out = []
    for lens in ("fish160", "fish180"):
        for mode in MODES:
            for e in ELEVS:
                for roll in (0.0, 90.0):
                    out += [replace(BEST, lens=lens, mode=mode, elev=(e,) * 3, az0=a, roll=roll) for a in (0.0, 30.0)]  # all3
                    out.append(replace(BEST, lens=lens, mode=mode, az=(OUT_AZ, OUT_AZ + 120.0, OUT_AZ + 240.0), elev=(e, 90.0, 90.0), roll=roll))
    out += [replace(BEST, lens="fish200", elev=(e,) * 3, az0=a, roll=r) for e in (60.0, 75.0, 90.0) for a in (0.0, 30.0) for r in (0.0, 90.0)]
    return out


def mixed() -> list[Layout]:
    """Two inward at 45° + one outward at `elev_out`; the inward pair at ±120° (equal) or ±150° from it. Four cameras: three
    inward at +90, +180, +270° from the outward one. And the control: four inward."""
    out = []
    for da in (0.0, 15.0, 30.0):
        a = OUT_AZ + da
        for eo in (110.0, 130.0, 150.0):
            out += [replace(BEST, az=(a, a + s, a - s), elev=(eo, 45.0, 45.0)) for s in (120.0, 150.0)]
            if da != 15.0:  # (a + 90 would sit on a leg mount)
                out.append(replace(BEST, az=(a, a + 90, a + 180, a + 270), elev=(eo, 45.0, 45.0, 45.0)))
    out.append(replace(BEST, az=(0.0, 90.0, 180.0, 270.0), elev=(45.0,) * 4))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="12")
    ap.add_argument("--report", action="store_true", help="only rewrite fish.md from the last fish.json")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.report:
        d = json.loads((OUT / "fish.json").read_text())
        (OUT / "fish.md").write_text(report(d["base"], d["rows"]) + "\n\n" + detail(d["rows"]))
        return
    rows: list[dict] = []
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4))) as ex:
        base = list(ex.map(job, [Layout.of(n) for n in RIM_PRESETS]))  # ext3_best, ext3_listed
        ref = Layout(az0=30.0)  # the preset ext3 (aim 300 mm over the center) as the base study scored it
        base.append(job(ref, rim(EXT3)) | {"label": "preset ext3"})
        for st in a.stages:
            rows += list(ex.map(job, sweep() if st == "1" else mixed(), chunksize=2))
    (OUT / "fish.json").write_text(json.dumps({"base": base, "rows": rows}, indent=1, default=jsonable))
    md = report(base, rows) + "\n\n" + detail(rows)
    (OUT / "fish.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
