"""Per-hit drive and plan statistics of bench JSONs (docs/rally.md §4.10): saturation against the plan's usage ratios.

    uv run python -m rally.hitstats design/out/rally/bench_x_a.json [more.json …] [--bins 0.7,0.8,0.85,0.9,0.95,1.0] [--fit]
"""

from __future__ import annotations

import argparse
import json

import numpy as np

NOM_TF = 0.7743


def hits(paths: list[str]) -> list[dict]:
    """Every hit with a plan and a drive record: tf, u, the usage ratios, sat_ms, rpm, the previous hit's tf."""
    out = []
    for p in paths:
        for r in json.load(open(p))["rows"]:
            prev = None
            for h in r.get("per_hit", []):
                pl, dr = h.get("plan"), h.get("drive")
                if pl and dr:
                    out.append({"seed": r["seed"], "tf": pl["tf"], "u": pl["u"], "theta": pl["theta"], **pl["use"],
                                "sat": dr["sat_ms"], "rpm": dr["rpm_max"], "fe": dr["follow_err_deg"],
                                "over": dr["over23_ms"], "prev": prev, "load": max(pl["use"]["rate"], pl["use"]["accel"])})
                    prev = pl["tf"]
    return out


def fit(H: list[dict], sat: np.ndarray) -> None:
    """Least squares of log(sat_ms + 0.5) on [1, |u| in m/s, min(rate usage, 1.5)] — rally/plan.py sat_ms, whose SAT_A, SAT_U,
    SAT_R it prints with the fit's R² and the ratio of the 99th percentile of sat to the fit's."""
    X = np.array([[1.0, abs(h["u"]) * 1e-3, min(h["rate"], 1.5)] for h in H])
    y = np.log(sat + 0.5)
    c, *_ = np.linalg.lstsq(X, y, rcond=None)
    r2 = 1.0 - float(((y - X @ c) ** 2).sum() / ((y - y.mean()) ** 2).sum())
    pred = np.exp(X @ c) - 0.5
    print(f"fit over {len(H)} hits: SAT_A, SAT_U, SAT_R = {c[0]:.2f}, {c[1]:.2f}, {c[2]:.2f}   R² {r2:.2f}   "
          f"p99 sat / p99 fit {np.percentile(sat, 99) / max(np.percentile(pred, 99), 1e-9):.1f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--fit", action="store_true", help="the expected-saturation fit rally/plan.py SAT_A/U/R come from")
    ap.add_argument("--bins", default="0,0.6,0.7,0.8,0.85,0.9,0.95,1.01")
    a = ap.parse_args()
    H = hits(a.files)
    sat = np.array([h["sat"] for h in H])
    if a.fit:
        fit(H, sat)
    print(f"{len(H)} hits; sat ms p50 {np.median(sat):.1f} p99 {np.percentile(sat, 99):.1f} max {sat.max():.1f}; "
          f">10 ms {(sat > 10).sum()}, >15 ms {(sat > 15).sum()}, >=20 ms {(sat >= 20).sum()}")
    for key in ("load", "accel", "rate", "u", "time"):
        x = np.array([h[key] for h in H])
        edges = [float(e) for e in a.bins.split(",")] if key != "u" else [0, 400, 500, 600, 700, 800, 900, 2000]
        print(f"--- by {key}")
        for lo, hi in zip(edges[:-1], edges[1:], strict=True):
            m = (x >= lo) & (x < hi)
            if m.any():
                print(f"  [{lo:6.2f},{hi:6.2f}) n {m.sum():5d} sat mean {sat[m].mean():5.2f} p99 {np.percentile(sat[m], 99):5.1f} "
                      f"max {sat[m].max():5.1f}  >10 {(sat[m] > 10).sum()}  >15 {(sat[m] > 15).sum()}")
    tf = np.array([h["tf"] for h in H])
    low = tf < NOM_TF * 0.99
    print(f"hits below the nominal tf: {low.sum()} ({100 * low.mean():.1f} %); at the lowest tf {(tf < NOM_TF * 0.89).sum()}")
    pv = np.array([np.nan if h["prev"] is None else h["prev"] for h in H])
    for lbl, m in (("after a hit at nominal", pv >= NOM_TF * 0.99), ("after a hit below it", pv < NOM_TF * 0.99)):
        mm = m & ~low
        if mm.any():
            print(f"  nominal-tf hits {lbl}: n {mm.sum()}, load mean {np.mean([H[i]['load'] for i in np.flatnonzero(mm)]):.3f}, "
                  f"sat mean {sat[mm].mean():.2f}, max {sat[mm].max():.1f}, >10 ms {(sat[mm] > 10).sum()}")


if __name__ == "__main__":
    main()
