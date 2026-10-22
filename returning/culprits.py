"""Which parts bind Return's strike sheets, and which of them cost strikes -> design/out/return/culprits.json.

The sheet walk (returning/sheet.py) records why each line stopped: θ_max per azimuth, s_lo and s_hi per θ
line (motion_space.json home.strike: a joint's limit less the operating error's share, a part pair's
clearance "over the error", a leg out of reach within the error). `CULPRITS` groups those texts by the parts
(leg numbers dropped: the six legs are one design). The map: per culprit and side, the lines it stops and
the error's share it quotes. The cost (returning/envelope.py's question, per culprit): the lines it stops,
and only those, opened by MM on its side; the cells (2 balls × 6 incoming × 15 bench targets, nominal
flight, 0.2 s lead) that then plan inside the 300 mm zone, against the unrelaxed planner's. Configurations
run in parallel, one process each.

    sh tools/lane.sh -m 0.5 16 uv run python -m returning.culprits
"""

from __future__ import annotations

import argparse
import copy
import json
import multiprocessing as mp
import re
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .reach import OUT

MM = 20.0  # mm a culprit's lines are opened by (envelope.py: a ±20 mm wall converts the most it can alone)


def culprit(text: str) -> str:
    """A stop's culprit: its kind and parts, the legs and numbers dropped."""
    if text.startswith("out of reach"):
        return "reach"
    m = re.search(r"(R\d) limit .*\((L\d+ )?(\S+) × (L\d+ )?(\S+)\)", text)
    if m:
        return f"{m.group(1)} limit: {m.group(3)} × {m.group(5)}"
    m = re.search(r"clearance bound L\d+ (\S+) × L\d+ (\S+)", text)
    if m:
        return "clearance: " + " × ".join(sorted((m.group(1), m.group(2))))
    return text


def error_share(text: str) -> float | None:
    """The operating error's share the text quotes (mm over the error, or deg of a joint)."""
    m = re.search(r"needs ≥ ([\d.]+) mm over the error", text) or re.search(r"− ([\d.]+)° error", text)
    return float(m.group(1)) if m else None


def lines(strike: dict) -> dict:
    """culprit -> side -> [(azimuth index, line index)] of the lines it stops."""
    out: dict = {}
    for i, a in enumerate(strike["azimuths"]):
        for j, (lo, hi) in enumerate(a["stops"]):
            for side, t in (("lo", lo), ("hi", hi)):
                out.setdefault(culprit(t), {}).setdefault(side, []).append((i, j))
    return out


def opened(pl, where: list, side: str, mm: float):
    """The planner with the sheet lines `where` opened by mm on `side` (a copy of its sheets)."""
    sh = copy.copy(pl.sheets)
    sh.lo, sh.hi = sh.lo.copy(), sh.hi.copy()
    for i, j in where:
        if side == "lo":
            sh.lo[i, j] -= mm
        else:
            sh.hi[i, j] += mm
    pl.sheets = sh
    return pl


def run(args) -> dict:
    from balance.ball import BALLS  # noqa: PLC0415 (in the worker)
    from host.returnbits import target_of  # noqa: PLC0415
    from host.returner import RADIUS  # noqa: PLC0415
    from returning.plan import Planner  # noqa: PLC0415
    from returning.strike import law  # noqa: PLC0415

    from .bench import TARGETS  # noqa: PLC0415
    from .envelope import ANGLES, RINGS  # noqa: PLC0415
    from .reach import INCOMING, LEAD, incoming, one, setup  # noqa: PLC0415
    name, side, where = args
    cam, z_b = setup()
    top_z = cam.center[2] + z_b + cam.plate_top
    out = []
    for b in ("golf", "pingpong"):
        ball = BALLS[b]
        pl = Planner(ball, law(ball), target_of(cam, z_b, 1e3, 180.0), cam.center, cam.plate_top, RADIUS)
        if where:
            pl = opened(pl, where, side, MM)
        for label, D, H, T in INCOMING:
            t, p, v = incoming(cam, z_b, ball, D, H, T)
            for d, az in TARGETS:
                centre = target_of(cam, z_b, d * 1e3, az)
                ok = False
                for rho in (0, *RINGS):
                    for k in range(1 if rho == 0 else ANGLES):
                        a = 2 * np.pi * k / ANGLES
                        pl.T = centre + [rho * np.cos(a), rho * np.sin(a), 0.0]
                        if one(pl, t, p, v, top_z, LEAD)[0] is not None:
                            ok = True
                            break
                    if ok:
                        break
                out.append(((b, label, d, az), ok))
    return {"culprit": name, "side": side, "lines": len(where), "cells": out}


def main() -> None:
    from catching.machine import assets  # noqa: PLC0415  (motion_space.json as the planner reads it)

    ap = argparse.ArgumentParser()
    ap.add_argument("-j", "--workers", type=int, default=None)
    a = ap.parse_args()
    strike = assets()[1]["home"]["strike"]
    L = lines(strike)
    share: dict = {}
    for az in strike["azimuths"]:
        for lo, hi in az["stops"]:
            for t in (lo, hi):
                if (e := error_share(t)) is not None:
                    share.setdefault(culprit(t), []).append(e)
    configs = [("none", "lo", [])] + [(c, s, w) for c, sides in L.items() for s, w in sides.items()]
    with ProcessPoolExecutor(a.workers or len(configs), mp.get_context("spawn")) as ex:
        res = list(ex.map(run, configs))
    base = {k for k, ok in res[0]["cells"] if ok}
    n = len(res[0]["cells"])
    print(f"unrelaxed: {len(base)}/{n} cells plan in the zone; each culprit's lines opened {MM:g} mm on its side:")
    rows = []
    for r in res[1:]:
        gain = sum(ok and k not in base for k, ok in r["cells"])
        e = share.get(r["culprit"], [])
        rows.append({"culprit": r["culprit"], "side": r["side"], "lines": r["lines"], "converted": gain,
                     "error_share": [min(e), max(e)] if e else None})
    rows.sort(key=lambda x: -x["converted"])
    for x in rows:
        print(f"  {x['culprit']:60} s_{x['side']}: {x['lines']:3} lines, +{x['converted']:2} cells (+{x['converted'] / n:.3f})"
              f"  error share {x['error_share']}")
    tmax = {}
    for az in strike["azimuths"]:
        tmax.setdefault(culprit(az["stop"]), []).append(az["phi"])
    print("θ_max stops:", {k: len(v) for k, v in tmax.items()})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "culprits.json").write_text(json.dumps({"mm": MM, "n_cells": n, "base": len(base), "culprits": rows,
                                                   "theta_max": tmax}, indent=1))
    print(f"-> {OUT / 'culprits.json'}")


if __name__ == "__main__":
    main()
