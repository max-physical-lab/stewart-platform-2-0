"""The ratio lever's Balance and Return arms against the base, paired (docs/mechanics.md §4).

    uv run python -m mech.ratiopair --balance N16=<montecarlo.json> N10=… --ret N16=<bench_*.json> N10=… [--base N16]

Balance (balance/montecarlo.py, same seed: draw i is the same case in every arm): success = on the plate and settled;
the gain's paired bootstrap 95 % interval, the settle time's median over the trials both settle. Return
(returning/bench.py, same seeds: (ball, incoming, d, az, seed) is the same throw): zone = planned, one contact, down
within 300 mm (bench.py ZONE, the headline); with the drives' saturation share and largest following error.
"""

from __future__ import annotations

import argparse
import json

import numpy as np

B = 4000


def gain(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> dict:
    d = b.astype(float) - a.astype(float)
    boot = d[rng.integers(0, d.size, (B, d.size))].mean(1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {"n": int(d.size), "base": float(a.mean()), "arm": float(b.mean()), "gain": float(d.mean()),
            "ci": [float(lo), float(hi)], "won": int((d > 0).sum()), "lost": int((d < 0).sum())}


def balance(path: str) -> dict:
    return {t["i"]: t for t in json.loads(open(path).read())["trials"]}


def ret(path: str) -> dict:
    rows = json.loads(open(path).read())["rows"]
    return {(r["ball"], r["incoming"], r["d"], r["az"], r["seed"]): r for r in rows}


def zone(r: dict) -> bool:
    from returning.bench import ZONE

    return bool(r.get("planned") and r.get("contacts") == 1 and r.get("err") is not None and r["err"] <= ZONE)


def pair(arms: dict, base: str, ok, extra) -> dict:
    rng = np.random.default_rng(0)
    out = {}
    for name, rows in arms.items():
        ks = sorted(set(rows) & set(arms[base]), key=str)
        a = np.array([ok(arms[base][k]) for k in ks])
        b = np.array([ok(rows[k]) for k in ks])
        out[name] = {**gain(a, b, rng), **extra([rows[k] for k in ks])}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--balance", nargs="*", default=[])
    ap.add_argument("--ret", nargs="*", default=[])
    ap.add_argument("--base", default="N16")
    ap.add_argument("-o", default=None)
    a = ap.parse_args()
    res = {}
    if a.balance:
        arms = {k: balance(v) for k, v in (s.split("=", 1) for s in a.balance)}

        def settle(ts):
            st = [t["settle"] for t in ts if not t["lost"] and t["settle"] is not None]
            return {"settle_med": float(np.median(st)) if st else None, "lost": sum(bool(t["lost"]) for t in ts)}

        res["balance"] = pair(arms, a.base, lambda t: not t["lost"] and t["settle"] is not None, settle)
    if a.ret:
        arms = {k: ret(v) for k, v in (s.split("=", 1) for s in a.ret)}

        def drives(rs):
            pl = [r for r in rs if r.get("planned")]
            return {"planned": len(pl) / max(len(rs), 1),
                    "load_sat": float(np.mean([(r.get("load_max") or 0) >= 0.999 for r in rs])),
                    "follow_max": float(max((r.get("follow_err_deg") or 0) for r in rs)),
                    "err_p50": float(np.median([r["err"] for r in pl if r.get("err") is not None] or [np.nan]))}

        res["return"] = pair(arms, a.base, zone, drives)
    for mode, r in res.items():
        for name, v in r.items():
            print(f"{mode:7} {name:10} {100 * v['arm']:.1f} % (base {100 * v['base']:.1f}) Δ {100 * v['gain']:+.1f} "
                  f"[{100 * v['ci'][0]:+.1f}, {100 * v['ci'][1]:+.1f}] (+{v['won']} −{v['lost']}) n {v['n']} "
                  + " ".join(f"{k} {x:.3g}" if isinstance(x, float) else f"{k} {x}" for k, x in v.items()
                             if k not in ("n", "base", "arm", "gain", "ci", "won", "lost")))
    if a.o:
        open(a.o, "w").write(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
