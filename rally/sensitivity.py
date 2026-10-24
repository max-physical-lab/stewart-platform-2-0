"""How well must the real machine's quantities be known for the wall rally to hold? (stage 4, returning/sensitivity.py
style) -> a table from rally/bench.py runs with one quantity held off its nominal (`--fix KEY=VALUE --tag _s_<tag>`),
paired seed by seed with the sweep's nominal (`--fix level=0 --tag _s_nom`).

The score: the failure rate per hit, λ = (rallies that ended, not at the cap) / (hits), the censored exponential's
maximum likelihood (a rally capped at MAX_HITS is a survivor, not a 100-hit rally); its mean rally length 1/λ, the 95 %
interval by resampling the rallies (B 4000; zero failures: the rule of three, ≥ hits/3). A step is TOLERATED when its
λ stays ≤ LAMBDA_OK (a mean rally of ≥ 100 hits) — the rally's target, not a margin on a headline share; and where it
fails, what ended it (the taxonomy) says why. Also the next contact's rms offset (mm), the deadbeat's per-hit error.

    uv run python -m rally.sensitivity design/out/rally [more dirs …] [-o design/out/rally/sensitivity.json]
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

LAMBDA_OK = 0.01  # failures per hit: a mean rally of 100 hits
CENSORED = ("cap", "time")  # rally/trial.py ends that are not failures
TAG = re.compile(r"bench_s_(\w+)\.json$")


def score(rows: list[dict], rng=None) -> dict:
    hits = np.array([r["hits"] for r in rows], float)
    fail = np.array([r["end"] not in CENSORED for r in rows], float)
    lam = fail.sum() / max(hits.sum(), 1.0)
    out = {"n": len(rows), "hits": int(hits.sum()), "failures": int(fail.sum()), "lambda": float(lam),
           "mean_len": float(1 / lam) if lam > 0 else None, "p_cap": float(1 - fail.mean())}
    if rng is not None and len(rows):
        i = rng.integers(0, len(rows), (4000, len(rows)))
        lb = fail[i].sum(1) / np.maximum(hits[i].sum(1), 1.0)
        out["lambda_ci"] = [float(np.percentile(lb, 2.5)), float(np.percentile(lb, 97.5))]
        if not fail.any():  # (none failed: the rule of three's upper bound)
            out["lambda_ci"] = [0.0, float(3 / max(hits.sum(), 1.0))]
    ends: dict = {}
    for r in rows:
        if r["end"] not in CENSORED:
            ends[r["end"]] = ends.get(r["end"], 0) + 1
    out["ends"] = ends
    nxt = [np.hypot(*x["next"]) for r in rows for x in r.get("per_hit", []) if x.get("next") is not None]
    out["next_rms"] = float(np.sqrt(np.mean(np.square(nxt)))) if nxt else None
    out["tolerated"] = bool(out.get("lambda_ci", [lam, lam])[0] <= LAMBDA_OK and lam <= LAMBDA_OK)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("-o", type=Path, default=None)
    a = ap.parse_args()
    rng = np.random.default_rng(0)
    arms = {}
    for d in a.dirs:
        for f in sorted(d.glob("bench_s_*.json")):
            m = TAG.search(f.name)
            if m:
                b = json.loads(f.read_text())
                arms[m[1]] = {"fix": b.get("fix"), "spec": b.get("spec"), **score(b["rows"], rng)}
                arms[m[1]]["seeds"] = sorted(r["seed"] for r in b["rows"])
    nom = arms.get("nom")
    print(f"{'arm':10} {'n':>3} {'hits':>5} {'fail':>4} {'λ/100':>6} {'95 %':>13} {'mean':>6} {'next':>6}  ok  ends")
    for k, s in sorted(arms.items(), key=lambda x: (x[0] != "nom", x[0])):
        if nom is not None and s["seeds"] != nom["seeds"]:
            print(f"{k}: not the nominal's seeds: skipped")
            continue
        ci = s.get("lambda_ci", [np.nan, np.nan])
        print(f"{k:10} {s['n']:3d} {s['hits']:5d} {s['failures']:4d} {100 * s['lambda']:6.2f} "
              f"[{100 * ci[0]:4.2f}, {100 * ci[1]:4.2f}] {s['mean_len'] or float('inf'):6.0f} "
              f"{s['next_rms'] or float('nan'):6.1f}  {'y' if s['tolerated'] else 'n'}   {s['ends']}")
    if a.o:
        a.o.write_text(json.dumps(arms, indent=1, default=float) + "\n")
        print(f"-> {a.o}")


if __name__ == "__main__":
    main()
