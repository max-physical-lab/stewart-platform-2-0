"""The ceiling levels of Catch's sensing, one drop grid on the plant (catching/trial.py), per sensor.

    sh tools/lane.sh 16 uv run python -m design.extcam_ceiling [--seeds 4]   -> design/out/extcam/ceiling.{json,md}

Levels, from today to the unreachable:
  under        the camera under the plate alone (as ever)
  ext3 / ext3_fast / ext3_ideal / ext3_best   it plus three cameras on the plate's rim (balance/extcam.py presets)
  oracle       the release told exactly (host/extfeed.py `expect`, the nominal flight), the hidden level ±1.5° still there
  NAME@L0      the same with the plate really level (the hidden error 0): what is left when the level is not in the way
Each case is let go at rest `height` mm over the plate top, `r` mm off the axis; the hidden level error per seed is drawn once
(U(±1.5°) per axis, balance/montecarlo.py) and shared by every sensor (the @L0 ones have none). Reported per (case, level): docked of n,
mean landing speed relative to the plate (mm/s), lost, the planner's failed plans.
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path as FPath

import numpy as np

from balance.extcam import RIM_PRESETS
from balance.exttrack import ExtOpt
from catching.trial import run

OUT = FPath(__file__).resolve().parent / "out" / "extcam"
CASES = [(500.0, 0.0), (1000.0, 0.0), (1000.0, 60.0), (2000.0, 0.0), (4000.0, 0.0)]  # (height mm, r mm)
LEVEL = 1.5  # deg per axis
SENSORS = ["under", "ext3", "ext3_fast", "ext3_ideal", *RIM_PRESETS]
LEVELS = [*SENSORS, "oracle", *(f"{n}@L0" for n in ["under", "ext3", "ext3_ideal", "ext3_best", "oracle"])]  # @L0: the plate really level


def trial(args) -> dict:
    level, (h, r), seed = args
    name, known = level.partition("@")[0], "@" in level
    lv = tuple(np.random.default_rng([seed, 17]).uniform(-LEVEL, LEVEL, 2))
    kw: dict[str, Any] = {"level": (0.0, 0.0) if known else lv}
    if name == "oracle":
        kw["told"] = True
    elif name != "under":
        kw["ext"] = ExtOpt(name)
    m, _ = run({"xy": [r, 0.0], "height": h}, "golf", seed=seed, **kw)
    return {"level": level, "h": h, "r": r, "seed": seed, "docked": bool(m.get("docked")), "v": m.get("land_v_rel"), "lost": bool(m["lost"]),
            "failed": m["failed"], "plans": m["plans"], "hop": m.get("hop")}


def table(rows: list[dict]) -> str:
    md = ["| sensor | " + " | ".join(f"{h:g} mm, r {r:g}" for h, r in CASES) + " |", "|---|" + "---|" * len(CASES)]
    for lv in LEVELS:
        cells = []
        for h, r in CASES:
            q = [x for x in rows if x["level"] == lv and x["h"] == h and x["r"] == r]
            v = [x["v"] for x in q if x["v"] is not None]
            cells.append(f"{sum(x['docked'] for x in q)}/{len(q)} · {np.mean(v):.0f} · lost {sum(x['lost'] for x in q)}" if v else f"landed 0/{len(q)} · lost {sum(x['lost'] for x in q)}")
        md.append(f"| {lv} | " + " | ".join(cells) + " |")
    return "\n".join(md)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=4)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(lv, c, s) for c in CASES for lv in LEVELS for s in range(a.seeds)]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4))) as ex:
        rows = list(ex.map(trial, jobs, chunksize=1))
    (OUT / "ceiling.json").write_text(json.dumps(rows, indent=1, default=float))
    md = "docked/n · mean landing speed relative to the plate (mm/s) · lost\n\n" + table(rows)
    (OUT / "ceiling.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
