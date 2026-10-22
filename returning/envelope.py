"""What converts Return's out-of-envelope throws: the strike sheets' limits relaxed, planner only -> design/out/return/envelope.json.

docs/return.md §6.5: of the bench's (ball, incoming, target) cells ~0.42 have nothing plannable inside the
300 mm zone on the nominal flight, bound by the sheets' stroke wall (56 of 77), the cranks' rate (20) and the
tilt cone (1), and no lead converts them. Here each limit is relaxed in the planner's own tables (the
certification is not touched: this sizes what a wider certified sheet, a faster drive or a steeper cone would
buy): the wall by `wall` mm both ways (every θ's s_lo − wall, s_hi + wall), the cone by `tilt` deg (θ_max + tilt,
the last certified line's stroke range held past it), the crank rate cap by `rate` (× 1 + rate). Per
configuration, every (ball, incoming, bench target) cell: does it plan at the centre, else at an aim on rings
of RINGS mm (ANGLES each) inside the zone; the gain is counted over the cells the unrelaxed planner cannot
plan in the zone. Configurations run in parallel (one process each).

    sh tools/lane.sh 14 uv run python -m returning.envelope
"""

from __future__ import annotations

import argparse
import copy
import json
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from .reach import OUT

ZONE = 300.0
RINGS = (100, 200, 300)
ANGLES = 12
CONFIGS = [(0, 0, 0)] + [(w, 0, 0) for w in (5, 10, 20, 40)] + [(0, t, 0) for t in (2, 5, 10)] + \
          [(0, 0, r) for r in (0.25, 0.5, 1.0)] + [(10, 5, 0.5), (20, 5, 0.5), (40, 10, 1.0)]  # (wall mm, tilt deg, rate)


def relaxed(pl, wall: float, tilt: float, rate: float):
    """The planner with its sheets and rate cap relaxed (copies: the cached tables stay as they are)."""
    sh = copy.copy(pl.sheets)
    m = int(np.ceil(tilt / sh.step)) + 1
    lo = np.pad(sh.lo, ((0, 0), (0, m)), constant_values=np.inf)
    hi = np.pad(sh.hi, ((0, 0), (0, m)), constant_values=-np.inf)
    for i in range(len(sh.phis)):
        k = int(np.flatnonzero(np.isfinite(sh.lo[i]))[-1])  # the last certified line
        lo[i, k + 1:k + 1 + m], hi[i, k + 1:k + 1 + m] = sh.lo[i, k], sh.hi[i, k]
    sh.lo, sh.hi, sh.tmax = lo - wall, hi + wall, sh.tmax + tilt
    rt = copy.copy(pl.rates)
    rt.rate = pl.rates.rate * (1 + rate)
    pl.sheets, pl.rates = sh, rt
    return pl


def run(args) -> dict:
    from balance.ball import BALLS  # noqa: PLC0415 (in the worker)
    from host.returnbits import target_of  # noqa: PLC0415
    from returning.plan import Planner  # noqa: PLC0415
    from returning.strike import law  # noqa: PLC0415

    from .reach import INCOMING, LEAD, incoming, one, setup  # noqa: PLC0415
    from .bench import TARGETS  # noqa: PLC0415
    wall, tilt, rate = args
    cells = [{"ball": b, "incoming": i[0], "d": d, "az": az} for b in ("golf", "pingpong") for i in INCOMING
             for d, az in TARGETS]
    cam, z_b = setup()
    top_z = cam.center[2] + z_b + cam.plate_top
    pls: dict = {}
    out = []
    for c in cells:
        ball = BALLS[c["ball"]]
        if c["ball"] not in pls:
            pls[c["ball"]] = relaxed(Planner(ball, law(ball), target_of(cam, z_b, 1e3, 180.0), cam.center, cam.plate_top,
                                             140.0), wall, tilt, rate)
        pl = pls[c["ball"]]
        _, D, H, T = next(i for i in INCOMING if i[0] == c["incoming"])
        t, p, v = incoming(cam, z_b, ball, D, H, T)
        centre = target_of(cam, z_b, c["d"] * 1e3, c["az"])
        got, bind = None, {}
        for rho in (0, *RINGS):
            for k in range(1 if rho == 0 else ANGLES):
                a = 2 * np.pi * k / ANGLES
                pl.T = centre + [rho * np.cos(a), rho * np.sin(a), 0.0]
                st, info = one(pl, t, p, v, top_z, LEAD)
                if st is not None:
                    got = rho
                    break
                bind[info.get("binding")] = bind.get(info.get("binding"), 0) + 1
            if got is not None:
                break
        out.append({**{k: c[k] for k in ("ball", "incoming", "d", "az")}, "centre": got == 0, "zone": got is not None,
                    "aim": got, "binding": None if got is not None else max(bind, key=lambda b: bind[b])})
    return {"wall": wall, "tilt": tilt, "rate": rate, "cells": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", "--workers", type=int, default=None)
    a = ap.parse_args()
    with ProcessPoolExecutor(a.workers or len(CONFIGS), mp.get_context("spawn")) as ex:
        res = list(ex.map(run, CONFIGS))
    base = {(c["ball"], c["incoming"], c["d"], c["az"]) for c in res[0]["cells"] if c["zone"]}
    n = len(res[0]["cells"])
    print(f"unrelaxed: {len(base)}/{n} cells plan in the zone")
    for r in res:
        cs = [c for c in r["cells"] if (c["ball"], c["incoming"], c["d"], c["az"]) not in base]
        binds: dict = {}
        for c in cs:
            if c["binding"]:
                binds[c["binding"]] = binds.get(c["binding"], 0) + 1
        print(f"wall {r['wall']:3} mm tilt {r['tilt']:3}° rate +{100 * r['rate']:3.0f} %: zone {sum(c['zone'] for c in cs):3}/{len(cs)} "
              f"(+{sum(c['zone'] for c in cs) / n:.3f} of all cells), centre {sum(c['centre'] for c in cs):3}; left {binds}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "envelope.json").write_text(json.dumps({"zone": ZONE, "rings": RINGS, "angles": ANGLES, "n_cells": n,
                                                   "configs": res}, indent=1, default=float))
    print(f"-> {OUT / 'envelope.json'}")


if __name__ == "__main__":
    main()
