"""Catch's tilt table (catching/tiltreach.py, motion_space.json home.tilt) rebuilt on a what-if motion space
(design/clampwhat.py variants): the same rays, the same certificate, the geometry changed in the collision model only.
Nothing touches web/assets; the result is a JSON beside the run.

    sh tools/lane.sh 4 uv run python -m design.clamptilt VARIANT [--all [--shard i/k]] [-j 4] -o out.json

--all: every ray (--shard i/k splits them); default: z 0…60 step 15 × az 0, 30, 60 (the grid repeats every 120° and mirrors: 15 rays of 504).
Output: {variant, z, az, d, rays: {"zi,ai": caps [d][sector]}, base: the assets' caps at the same rays, summary}.
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from balance.cone import _Corners, certify_sector
from balance.envelope import balance_pose
from catching import tiltreach as tr
from space.cores import count, workers
from space.need import finish
from space.project import ladder
from space.space import FAST
from twin.space import _stop

from .clampwhat import build

_sp = None


def _init(variant: str) -> None:
    global _sp
    _sp, _ = build(variant)


def ray(sp, z: float, az: float):
    """catching/tiltreach.ray on sp, plus per (d, sector) what stops the cone just past its cap: ('' at cap_max)."""
    P = sp.platform()
    r = sp.segment(P, [0.0, 0.0, z, 0.0, 0.0, 0.0], meshes=FAST)
    if r["stop"] is not None:
        raise RuntimeError(f"the centre line stops below z {z}: {r['stop']}")
    L = ladder(sp)
    out, why, c, s = [], [], math.cos(math.radians(az)), math.sin(math.radians(az))
    for d in tr.DS:
        r = sp.segment(P, [d * c, d * s, z, 0.0, 0.0, 0.0], meshes=FAST)
        if r["stop"] is not None:
            break
        corners = _Corners(sp, r["pose"], np.zeros(3), P=P)
        row, wrow = [], []
        for k in range(tr.SECTORS):
            res = certify_sector(corners, sp.err, tr.CAP, False,
                                 (2 * math.pi * k / tr.SECTORS, 2 * math.pi * (k + 1) / tr.SECTORS, 1), tr.RES)
            row.append(res["cap_certified"])
            wrow.append(_binder(sp, L, corners, res) if res["worst"] else "")
        out.append(row)
        why.append(wrow)
        P.restore(corners.s0)
    pad = len(tr.DS) - len(out)
    return out + [[0.0] * tr.SECTORS] * pad, why + [[""] * tr.SECTORS] * pad


def _binder(sp, L, corners, res) -> str:
    th, ph = res["worst"]["theta"], res["worst"]["push"]
    for dth in (0.0, 0.02, 0.05, 0.1, 0.25):
        corners.P.restore(corners.s0)
        st = L[0].check(corners.P, balance_pose(corners.home, corners.c, th + dth, ph), FAST)["stop"]
        if st is not None:
            return _stop(finish(st))["text"]
    return "?"


def _ray(job):
    return job[0], ray(_sp, *job[1])


def run(variant: str, jobs: list, j: int) -> dict:
    t0, got = time.time(), {}
    with ProcessPoolExecutor(j, mp.get_context("spawn"), initializer=_init, initargs=(variant,)) as ex:
        for key, caps in ex.map(_ray, jobs, chunksize=1):
            got[key] = caps
    return {"rays": got, "seconds": round(time.time() - t0, 1)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("variant")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--shard", default="0/1", help="i/k: only rays pick[i::k] (a build split over processes or machines)")
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    ms = json.loads(tr.ASSET.read_text())
    tilt = ms["home"]["tilt"]
    zs, azs = tilt["z"], tilt["az"]
    base = np.array(tilt["cap"])
    pick = [(zi, ai) for zi in range(len(zs)) for ai in range(len(azs))] if a.all else \
        [(zs.index(z), azs.index(az)) for z in (0.0, 15.0, 30.0, 45.0, 60.0) for az in (0.0, 30.0, 60.0)]
    i, k = (int(x) for x in a.shard.split("/"))
    pick = pick[i::k]
    jobs = [(f"{zi},{ai}", (zs[zi], azs[ai])) for zi, ai in pick]
    out = run(a.variant, jobs, a.j or workers())
    new = {k: np.array(v[0]) for k, v in out["rays"].items()}  # d × sector
    why = {k: v[1] for k, v in out["rays"].items()}
    diff = np.stack([new[f"{zi},{ai}"] - base[zi, ai] for zi, ai in pick])  # ray × d × sector
    wk = np.stack([base[zi, ai] for zi, ai in pick]).max(2) > 0
    below = np.stack([base[zi, ai] for zi, ai in pick]) < tilt["cap_max"] - 0.01
    out.update({"variant": a.variant, "z": zs, "az": azs, "d": tilt["d"], "rays": {k: v.tolist() for k, v in new.items()}, "why": why,
                "base": {f"{zi},{ai}": base[zi, ai].tolist() for zi, ai in pick},
                "summary": {"rays": len(pick), "walkable_nodes": int(wk.sum()),
                            "cells_below_cap_max": int(below.sum()), "cells_raised": int((diff > 0.01).sum()),
                            "cells_lowered": int((diff < -0.01).sum()),
                            "mean_gain_on_cells_below_cap_max": float(diff[below].mean()) if below.any() else 0.0,
                            "max_gain": float(diff.max())}})
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(out))
    print(json.dumps(out["summary"]), flush=True)


if __name__ == "__main__":
    main()
