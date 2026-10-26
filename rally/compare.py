"""Bench JSONs against bench JSONs, paired on seed (docs/rally.md §4.10).

    uv run python -m rally.compare main=a.json,b.json new=c.json,d.json [more …] [--ref main] [--boot 4000]

Per group: rallies, failures (an end other than cap / time), hits, drive violations (any limit broken in a hit's window,
the gate or not), the longest saturation per hit (p50 / p99 / max, hits past 10 and 15 ms), the strike speed u (max, hits
past 800 mm/s), the crank speed (max rpm), hits below the nominal flight time, the next contact's rms (mm; p99) and the
tick thread's p99 per rally (median). Against `--ref` (default: the first group), the paired difference of the rallies'
next-contact rms over the seeds in both (mean and 95 % bootstrap over seeds) and of the rallies' share of hits past 10 ms.
"""

from __future__ import annotations

import argparse
import json

import numpy as np

from .hitstats import NOM_TF
from .sensitivity import CENSORED


def load(spec: str) -> dict[int, dict]:
    rows: dict[int, dict] = {}
    for p in spec.split(","):
        for r in json.load(open(p))["rows"]:
            rows[r["seed"]] = r
    return rows


def rally_stats(r: dict) -> dict:
    per = r.get("per_hit", [])
    nxt = np.array([np.hypot(*h["next"]) for h in per if h.get("next") is not None])
    sat = np.array([h["drive"]["sat_ms"] for h in per if h.get("drive")])
    return {"rms": float(np.sqrt(np.mean(nxt ** 2))) if nxt.size else np.nan, "n10": float((sat > 10).mean()) if sat.size else np.nan}


def boot(d: np.ndarray, n: int, rng) -> tuple[float, float, float]:
    d = d[np.isfinite(d)]
    m = rng.choice(d, (n, d.size)).mean(1)
    return float(d.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def summary(rows: dict[int, dict]) -> dict:
    R = list(rows.values())
    per = [h for r in R for h in r.get("per_hit", [])]
    sat = np.array([h["drive"]["sat_ms"] for h in per if h.get("drive")])
    u = np.array([h["plan"]["u"] for h in per if h.get("plan")])
    tf = np.array([h["plan"]["tf"] for h in per if h.get("plan")])
    nxt = np.array([np.hypot(*h["next"]) for h in per if h.get("next") is not None])
    rpm = np.array([h["drive"]["rpm_max"] for h in per if h.get("drive")])
    tick = [r["step_us_p99"] for r in R if "step_us_p99" in r]
    bad = [h for h in per if h.get("drive") and h["drive"]["violated"]]
    return {"rallies": len(R), "failed": sum(r["end"] not in CENSORED for r in R),
            "ends": {e: sum(r["end"] == e for r in R) for e in sorted({r["end"] for r in R}) if e not in CENSORED},
            "hits": sum(r["hits"] for r in R), "violations": len(bad) + sum(bool(r.get("limit_tail")) for r in R),
            "sat": [float(np.median(sat)), float(np.percentile(sat, 99)), float(sat.max())],
            "over10": int((sat > 10).sum()), "over15": int((sat > 15).sum()), "u_max": float(u.max()) if u.size else np.nan, "u800": int((u >= 800).sum()),
            "rpm_max": float(rpm.max()), "below": float((tf < NOM_TF * 0.99).mean()) if tf.size else np.nan, "low": int((tf < NOM_TF * 0.89).sum()),
            "rms": float(np.sqrt(np.mean(nxt ** 2))), "p99": float(np.percentile(nxt, 99)),
            "tick": float(np.median(tick)) if tick else None}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("groups", nargs="+", help="label=file[,file…]")
    ap.add_argument("--ref")
    ap.add_argument("--boot", type=int, default=4000)
    a = ap.parse_args()
    G = {g.split("=", 1)[0]: load(g.split("=", 1)[1]) for g in a.groups}
    ref = a.ref or next(iter(G))
    rng = np.random.default_rng(0)
    for k, rows in G.items():
        s = summary(rows)
        print(f"{k:10s} rallies {s['rallies']} failed {s['failed']} {s['ends']} hits {s['hits']} viol {s['violations']} | "
              f"sat ms p50/p99/max {s['sat'][0]:.1f}/{s['sat'][1]:.1f}/{s['sat'][2]:.1f} >10 {s['over10']} >15 {s['over15']} | "
              f"u max {s['u_max']:.0f} >=800 {s['u800']} rpm {s['rpm_max']:.0f} | below nominal {100 * s['below']:.1f} % "
              f"lowest {s['low']} | next rms {s['rms']:.2f} p99 {s['p99']:.1f} | tick p99 {s['tick']}")
    for k, rows in G.items():
        if k == ref:
            continue
        both = sorted(set(rows) & set(G[ref]))
        st = {s: (rally_stats(G[ref][s]), rally_stats(rows[s])) for s in both}
        for key, lbl in (("rms", "next rms mm"), ("n10", "share of hits > 10 ms")):
            d = np.array([b[key] - r[key] for r, b in st.values()])
            m, lo, hi = boot(d, a.boot, rng)
            print(f"  {k} - {ref} paired on {len(both)} seeds, {lbl}: {m:+.4f} [{lo:+.4f}, {hi:+.4f}]")


if __name__ == "__main__":
    main()
