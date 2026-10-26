"""Catch's certified tilt off the centre line -> motion_space.json home.tilt.

    uv run python -m catching.tiltreach [-j N]   (a step of `npm run space`, after catching.lateral; ~0.9 GB a process)
    … --shard 0,1/3 --part a.json; … --merge a.json b.json   (a build split across machines)

Steer tilts the plate at its touches wherever the slide has it (catching/steer.py), and the glide home carries
Balance's tilt from there (host/catch.py); home's certified cone (balance/cone.py, home.balance) holds only at
x = y = 0, and home.lateral certifies the level plate. Replayed through space/collide.py, steer's tilted poses
off the centre went past R1 (same-leg crank_yoke/clamp × rod/end_plate) at 4° already (docs/catching-frontier.md
§2). This table bounds them: at every node (z, az, d) of the lateral grid (Z_STEP, A_STEP; DS along each ray,
out to where the fast wall's walk from (0, 0, z) stops), the base pose (d·cos az, d·sin az, z, 0, 0, 0) walked
there and, per push sector (SECTORS of the azimuth φ of the plate normal, balance/envelope.py tilt's
convention), the largest tilt θ ≤ CAP whose whole cone sector about the pose's origin is certified: balance/cone.py
certify_sector, its 2-D cover on the fast wall with the operating error (every pose of the sector inside a
certified ball: a walk's guarantee, home.lateral's and home.balance's; own balls are not asked). A node past the
walk's stop is 0. Between nodes the planner reads the conservative interpolation (catching/tiltcap.py: the least
of the bracketing nodes), as home.lateral's polygon: certified at the nodes, not between them. DS is 2.5 mm apart
near the centre line: at the heave's top (z 80–85) the lateral reach is 3–7 mm, and a 10 mm bracket there read 0.

home.tilt = {version, wall, z, az, d (mm, deg), sectors, cap_max, cap (deg: z × az × d × sector), err, nodes,
checks, seconds}; a consumer refuses another VERSION (this table is not under space's SEARCH: a post-step,
as home.lateral and home.strike).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from balance.cone import _Corners, certify_sector
from space.cores import count, workers
from space.space import FAST
from twin.space import Space, current_signature

from .lateral import A_STEP, Z_STEP

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
VERSION = 2  # bump with any change to what the table certifies (catching/tiltcap.py refuses another)
DS = (0.0, 2.5, 5.0, 7.5, 10.0, 12.5, 15.0, 20.0, 25.0, *(10.0 * k for k in range(3, 15)))  # mm: the nodes along a ray (to
# 140: past every lateral wall, home.lateral r ≤ 113)
SECTORS = 8  # push sectors (45°: balance/cone.py's first φ cells)
CAP = 8.0  # deg: the most any Catch tilt asks (steer's conditional 8°)
RES = 0.25  # deg: each cap to this (the cap search halves its interval: 0.01° costs ~5 more rounds near the walls)


def ray(job: tuple) -> tuple[list[list[float]], int]:
    """(caps per d node per sector, corner checks) along the ray at height z toward az (deg); job = (z, az[, cap]): `cap`
    (default CAP) is catching/ceiling.py's higher table, the screen of what Catch's 8° costs (not the asset)."""
    z, az, *rest = job
    cap = rest[0] if rest else CAP
    space = Space()
    srv = space.srv.space
    assert srv.err is not None  # (the engine carries the operating error: twin/space.py)
    P = srv.platform()
    r = srv.segment(P, [0.0, 0.0, z, 0.0, 0.0, 0.0], meshes=FAST)
    if r["stop"] is not None:
        raise RuntimeError(f"the centre line stops below z {z}: {r['stop']}")
    ds = DS
    out, checks, c, s = [], 0, math.cos(math.radians(az)), math.sin(math.radians(az))
    for d in ds:
        r = srv.segment(P, [d * c, d * s, z, 0.0, 0.0, 0.0], meshes=FAST)
        if r["stop"] is not None:
            break
        corners = _Corners(srv, r["pose"], np.zeros(3), P=P)
        out.append([certify_sector(corners, srv.err, cap, False,
                                   (2 * math.pi * k / SECTORS, 2 * math.pi * (k + 1) / SECTORS, 1), RES)["cap_certified"]
                    for k in range(SECTORS)])
        checks += corners.checks
        P.restore(corners.s0)  # back at the node: the walk goes on from it
    out += [[0.0] * SECTORS] * (len(ds) - len(out))
    space.close()
    return out, checks


def _jobs(lateral: dict) -> tuple[list[float], list[float], list[tuple[float, float]]]:
    zs, azs = [float(z) for z in lateral["z"]], [float(a) for a in lateral["az"]]
    assert azs[1] - azs[0] == A_STEP and zs[1] - zs[0] == Z_STEP, "home.lateral's grid is this table's"
    return zs, azs, [(z, a) for z in zs for a in azs]


def part(lateral: dict, j: int, picks: list[int], k: int, cap: float = CAP) -> dict:
    """The rays jobs[i::k] for each i in picks (a shard: two machines split a build; `merge` joins them)."""
    _, _, jobs = _jobs(lateral)
    mine = sorted(n for i in picks for n in range(i, len(jobs), k))
    t0 = time.time()
    with ProcessPoolExecutor(j) as ex:
        got = list(ex.map(ray, [(*jobs[n], cap) for n in mine], chunksize=1))
    return {"version": VERSION, "n": len(jobs), "rays": {str(n): g for n, g in zip(mine, got)},
            "seconds": round(time.time() - t0, 1)}


def merge(lateral: dict, parts: list[dict], cap: float = CAP) -> dict:
    zs, azs, jobs = _jobs(lateral)
    got: dict = {}
    for pt in parts:
        if pt["version"] != VERSION or pt["n"] != len(jobs):
            raise SystemExit("tiltreach: a part of another version or grid")
        got.update({int(n): g for n, g in pt["rays"].items()})
    if sorted(got) != list(range(len(jobs))):
        raise SystemExit(f"tiltreach: the parts cover {len(got)} of {len(jobs)} rays")
    rows = [got[n] for n in range(len(jobs))]
    cap = [[rows[i * len(azs) + k][0] for k in range(len(azs))] for i in range(len(zs))]
    return {"version": VERSION, "wall": "fast", "z": zs, "az": azs,
            "d": [float(d) for d in DS], "sectors": SECTORS, "cap_max": cap,
            "cap": cap, "err": lateral["err"], "nodes": sum(1 for g in rows for row in g[0] if any(row)),
            "checks": sum(g[1] for g in rows), "seconds": round(sum(pt["seconds"] for pt in parts), 1)}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="processes (default: space/cores.py)")
    ap.add_argument("--shard", default=None, help="i[,i…]/k: only those rays (jobs[i::k]) into --part, not the assets")
    ap.add_argument("--part", type=Path, default=None, help="the shard's output (JSON)")
    ap.add_argument("--merge", type=Path, nargs="+", default=None, help="parts that together cover every ray")
    a = ap.parse_args()
    data = json.loads(ASSET.read_text())
    signature = data["signature"]
    if current_signature() != signature or "lateral" not in data["home"]:
        raise SystemExit(f"{ASSET.name}: another motion space than the assets', or no home.lateral: run `npm run space`")
    lateral = data["home"]["lateral"]
    if a.shard is not None:
        picks, k = a.shard.split("/")
        if a.part is None:
            raise SystemExit("tiltreach: --shard needs --part")
        pt = part(lateral, a.j or workers(), [int(x) for x in picks.split(",")], int(k))
        a.part.parent.mkdir(parents=True, exist_ok=True)
        a.part.write_text(json.dumps(pt))
        print(f"-> {a.part}: {len(pt['rays'])} of {pt['n']} rays in {pt['seconds']} s")
        return
    if a.merge is not None:
        tilt = merge(lateral, [json.loads(f.read_text()) for f in a.merge])
    else:
        tilt = merge(lateral, [part(lateral, a.j or workers(), [0], 1)])
    data = json.loads(ASSET.read_text())  # again: written meanwhile?
    if data["signature"] != signature:
        raise SystemExit(f"{ASSET.name} changed while the table was certified: run `npm run space`")
    data["home"]["tilt"] = tilt
    fd, tmp = tempfile.mkstemp(dir=ASSET.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=1, ensure_ascii=False))
        os.chmod(tmp, ASSET.stat().st_mode & 0o777)
        os.replace(tmp, ASSET)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    c = np.array(tilt["cap"])
    print(f"-> {ASSET} home.tilt: {len(tilt['z'])} heights × {len(tilt['az'])} azimuths × {len(tilt['d'])} d × "
          f"{SECTORS} sectors, {tilt['nodes']} nodes, {tilt['checks']} corner checks, {tilt["seconds"]} s (the parts' wall time); "
          f"on the centre line, the least cap per z: {dict(zip(tilt['z'], c[:, :, 0].min((1, 2)).round(2).tolist()))}")


if __name__ == "__main__":
    main()
