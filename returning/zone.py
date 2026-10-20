"""Return scored as "lands inside a zone" (radius R mm around the target), not by its error -> design/out/return/zone.json.

`curve`: from bench files already run (returning/bench.py), P(error ≤ R) for each R in RADII, every throw counted
(no plan, more than one contact or no landing: a miss), with bootstrap 95 % intervals (B resamples of the
throws) and the paired difference against the first arm, over every throw, the near field, the far field
and the achievable set's cells (reach.json).

`relax`: does aiming anywhere inside the zone, not at its centre, plan more throws? For each (ball, incoming,
bench target) on the nominal flight with reach.py's lead: the plan to the target itself, else to the nearest
point on rings of RINGS mm around it (ANGLES each) that plans; the planner's σ_L of each. A Rayleigh model
(an aim ρ off the centre, landing spread σ = K·σ_L per axis, K calibrated so the model's P(≤ 100 mm) of the
bench's planned throws at their own σ_L matches theirs) turns them into P(in zone): the exact policy (the
target or nothing) against the relaxed one (the best aim point inside the zone), per R.

    uv run python -m returning.zone curve today=<dir>/bench.json fish180=<dir>/bench_ext3_fish180.json …
    uv run python -m returning.zone relax --bench <dir>/bench.json        # planner only, ~3 min
"""

from __future__ import annotations

import argparse
import json

import numpy as np

from balance.ball import BALLS

from .pairs import err, key
from .reach import INCOMING, LEAD, OUT, incoming, one, setup

RADII = (50, 100, 150, 200, 300)
RINGS = tuple(range(25, 301, 25))
ANGLES = 12
FAR = ("flat 2 m", "throw 2 m", "throw 3 m")
B = 4000


def curve(arms: dict, reach: dict | None) -> dict:
    rows = {a: {key(r): r for r in json.load(open(p))["rows"]} for a, p in arms.items()}
    ks = sorted(set.intersection(*[set(d) for d in rows.values()]))
    cells = None if reach is None else {
        (b, inc["label"], r["target_d"][i], r["target_az"][j]) for b, r in reach.items() for inc in r["incoming"]
        for i, row in enumerate(inc["grid"]) for j, c in enumerate(row) if c["ok"]}
    rng = np.random.default_rng(0)
    base = next(iter(arms))
    out: dict = {"radii": list(RADII), "B": B, "base": base}
    pops = {"all": lambda k: True, "near": lambda k: k[1] not in FAR, "far": lambda k: k[1] in FAR}
    if cells is not None:
        pops["reach"] = lambda k: k[:4] in cells
    for pop, sel in pops.items():
        kk = [k for k in ks if sel(k)]
        idx = rng.integers(0, len(kk), (B, len(kk)))
        E = {a: np.array([err(rows[a][k]) for k in kk]) for a in arms}
        res = out.setdefault(pop, {"n": len(kk)})
        for a in arms:
            r: dict = {"planned": float(np.mean([bool(rows[a][k].get("planned")) for k in kk]))}
            res[a] = r
            for R in RADII:
                h, h0 = E[a] <= R, E[base] <= R
                hb, db = h[idx].mean(1), h[idx].mean(1) - h0[idx].mean(1)
                r[R] = {"p": float(h.mean()), "ci": np.percentile(hb, [2.5, 97.5]).tolist(),
                        "d": float(h.mean() - h0.mean()), "d_ci": np.percentile(db, [2.5, 97.5]).tolist()}
    return out


def p_zone(rho, sigma, R, n: int = 400) -> np.ndarray:
    """P(|x| ≤ R) of x ~ N((ρ, 0), σ² I₂) (the Rice distribution's CDF, by quadrature over the angle)."""
    rho, sigma = np.broadcast_arrays(np.asarray(rho, float), np.asarray(sigma, float))
    th = (np.arange(n) + 0.5) * 2 * np.pi / n
    # around the aim: angle uniform, radius Rayleigh; a ray at θ is inside the zone between its roots r1 < r2
    c = rho[..., None] * np.cos(th)
    disc = R ** 2 - (rho[..., None] * np.sin(th)) ** 2
    q = np.sqrt(np.maximum(disc, 0.0))
    r1, r2 = np.maximum(-c - q, 0.0), np.maximum(-c + q, 0.0)
    F = lambda r: 1 - np.exp(-r ** 2 / (2 * sigma[..., None] ** 2))  # noqa: E731
    pr = np.where(disc > 0, F(r2) - F(r1), 0.0)
    return pr.mean(-1)


def calibrate(bench: str) -> float:
    """K: the bench's planned throws' P(≤ 100) against the model's at σ = K·σ_L, aim 0."""
    rows = [r for r in json.load(open(bench))["rows"] if r.get("planned") and r.get("contacts") == 1 and r.get("sigma_L")]
    e = np.array([err(r) for r in rows])
    s = np.array([r["sigma_L"] for r in rows])
    ks = np.linspace(0.5, 4, 351)
    want = float(np.mean(e <= 100))
    got = [float(np.mean(p_zone(0.0, k * s, 100.0))) for k in ks]
    return float(ks[int(np.argmin(np.abs(np.array(got) - want)))])


def relax(K: float, balls=("golf", "pingpong")) -> dict:
    from host.returnbits import target_of  # noqa: PLC0415
    from returning.plan import Planner  # noqa: PLC0415
    from returning.strike import law  # noqa: PLC0415

    from .bench import TARGETS  # noqa: PLC0415
    cam, z_b = setup()
    top_z = cam.center[2] + z_b + cam.plate_top
    out: dict = {"K": K, "lead": LEAD, "rings": list(RINGS), "angles": ANGLES, "cells": []}
    for name in balls:
        ball = BALLS[name]
        pl = None
        for label, D, H, T in INCOMING:
            t, p, v = incoming(cam, z_b, ball, D, H, T)
            for d, az in TARGETS:
                c = target_of(cam, z_b, d * 1e3, az)
                if pl is None:
                    pl = Planner(ball, law(ball), c, cam.center, cam.plate_top, 140.0)
                found = []  # (ρ, σ_L) of the aims that plan, nearest ring first, every angle of a ring
                for rho in (0, *RINGS):
                    for k in range(1 if rho == 0 else ANGLES):
                        a = 2 * np.pi * k / ANGLES
                        pl.T = c + [rho * np.cos(a), rho * np.sin(a), 0.0]
                        st, _ = one(pl, t, p, v, top_z, LEAD)
                        if st is not None:
                            found.append((rho, st["sigma"]))
                    if found and rho >= max(r for r, _ in found) + 100:
                        break  # (rings past the nearest aim by 100 mm cannot do better in a ≤ 300 mm zone)
                cell: dict = {"ball": name, "incoming": label, "d": d, "az": az, "exact": bool(found and found[0][0] == 0),
                        "nearest": min((r for r, _ in found), default=None)}
                for R in RADII:
                    ex = float(p_zone(0.0, K * found[0][1], R)) if cell["exact"] else 0.0
                    rel = max((float(p_zone(r, K * s, R)) for r, s in found if r < R), default=0.0)
                    cell[R] = {"exact": ex, "relaxed": max(ex, rel)}
                out["cells"].append(cell)
                print(f"{name} {label:11} {d} {az:5}: exact {cell['exact']!s:5} nearest {cell['nearest']}", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("curve")
    c.add_argument("arms", nargs="+", help="name=bench.json (the first is the base of the differences)")
    c.add_argument("--reach", default=None, help="reach.json of the same ref (the achievable set's cells)")
    r = sub.add_parser("relax")
    r.add_argument("--bench", required=True, help="a bench.json (calibrates K)")
    a = ap.parse_args()
    if a.cmd == "curve":
        res = curve(dict(s.split("=", 1) for s in a.arms), None if a.reach is None else json.load(open(a.reach)))
        for pop in ("all", "near", "far", "reach"):
            if pop not in res:
                continue
            print(f"== {pop} (n {res[pop]['n']})")
            for arm, v in res[pop].items():
                if arm != "n":
                    print(f"  {arm:10} planned {v['planned']:.3f} " + " ".join(
                        f"{R}:{v[R]['p']:.3f}[{v[R]['ci'][0]:.3f},{v[R]['ci'][1]:.3f}]" for R in RADII))
        name = "zone.json"
    else:
        K = calibrate(a.bench)
        print(f"K = {K:.2f}")
        res = relax(K)
        cells = res["cells"]
        for R in RADII:
            ex = np.mean([c[R]["exact"] for c in cells])
            rel = np.mean([c[R]["relaxed"] for c in cells])
            print(f"R {R:3}: P(in zone) exact {ex:.3f} relaxed {rel:.3f}  plannable {np.mean([c['exact'] for c in cells]):.3f} "
                  f"→ {np.mean([c['nearest'] is not None and c['nearest'] < R for c in cells]):.3f}")
        name = "zone_relax.json"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(res, indent=1, default=float))
    print(f"-> {OUT / name}")


if __name__ == "__main__":
    main()
