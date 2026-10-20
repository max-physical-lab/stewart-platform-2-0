"""What learning κ buys, from the two-throw Monte Carlo (returning/bench.py --throws 2) -> pairs.json.

Every throw counts (no selection on "both struck"): a throw with no strike planned, more than one contact,
or no landing is a miss, its error +∞. The population is chosen by the input, not the outcome: the cells of
the achievable set (reach.json: the planner on the nominal flight, before any run; so the median is
finite), and every throw ("all": the hit rate). Per
arm (a set of bench2 files: learn, the no-learn control, the model-mismatch truth) and ball: the first and second throws' p50 error and hit rate (≤ TOL), and the
second-minus-first differences with paired bootstrap 95 % intervals (B resamples of the samples, the pair
kept). Between arms (same seeds: the same machine, ball and throw), the second throws' difference, paired
the same way.

    uv run python -m returning.pairs learn=design/out/return/bench2_[0-9].json \
        control=design/out/return/bench2_ctl_*.json mismatch=design/out/return/bench2_mm_*.json
"""

from __future__ import annotations

import argparse
import glob
import json

import numpy as np

from .bench import ZONE

TOL = ZONE  # mm: a hit (the success zone; --tol 100 the precise hit of §5.2's tables)
from .reach import OUT

B = 4000


def reachable() -> set:
    """(ball, incoming, d, az) of the achievable set's cells."""
    res = json.loads((OUT / "reach.json").read_text())
    return {(b, inc["label"], r["target_d"][i], r["target_az"][j]) for b, r in res.items() for inc in r["incoming"]
            for i, row in enumerate(inc["grid"]) for j, c in enumerate(row) if c["ok"]}


def err(m: dict) -> float:
    ok = m.get("planned") and m.get("contacts") == 1 and m.get("err") is not None
    return float(m["err"]) if ok else np.inf


def key(r: dict) -> tuple:
    return r["ball"], r["incoming"], r["d"], r["az"], r["seed"]


def load(pattern: str, cells: set | None) -> dict:
    rows = sum((json.loads(open(f).read())["rows"] for f in sorted(glob.glob(pattern))), [])
    return {key(r): (err(r["before"][0]) if "before" in r else err(r), err(r)) for r in rows
            if cells is None or key(r)[:4] in cells}


def stats(e: np.ndarray) -> tuple[float, float]:
    return float(np.median(e)), float(np.mean(e <= TOL))


def ci(a: np.ndarray, b: np.ndarray, rng) -> dict:
    """b − a (paired): Δp50, Δhit and their bootstrap 95 % intervals."""
    i = rng.integers(0, len(a), (B, len(a)))
    with np.errstate(invalid="ignore"):
        d50 = np.median(b[i], 1) - np.median(a[i], 1)
    dh = np.mean(b[i] <= TOL, 1) - np.mean(a[i] <= TOL, 1)
    (p0, h0), (p1, h1) = stats(a), stats(b)
    q = lambda x: [float(v) for v in np.nanpercentile(x, [2.5, 97.5])]  # noqa: E731
    return {"n": len(a), "p50": [p0, p1], "hit": [h0, h1], "d_p50": p1 - p0, "d_p50_ci": q(d50),
            "d_hit": h1 - h0, "d_hit_ci": q(dh)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("arms", nargs="+", help="name=glob of bench files (bench2: two throws; bench: one, its own pair)")
    ap.add_argument("--every", action="store_true", help="between arms over every throw, not the achievable set's cells "
                    "(an arm that widens the set: early commitment)")
    ap.add_argument("-o", default="pairs.json")
    ap.add_argument("--tol", type=float, default=ZONE, help="mm: a hit (default the success zone)")
    a = ap.parse_args()
    global TOL
    TOL = a.tol
    rng = np.random.default_rng(0)
    out: dict = {"tol": TOL, "B": B, "within": {}, "between": {}, "all": {}}
    cells = None if a.every else reachable()
    for s in a.arms:
        name, pat = s.split("=", 1)
        d = load(pat, None)
        for ball in sorted({k[0] for k in d}):
            ks = [k for k in d if k[0] == ball]
            r = out["all"][f"{name}|{ball}"] = ci(np.array([d[k][0] for k in ks]), np.array([d[k][1] for k in ks]), rng)
            print(f"{name:9} {ball:9} all {r['n']:3} throws: hit {r['hit'][0]:.3f} -> {r['hit'][1]:.3f} "
                  f"(Δ {r['d_hit']:+.3f}, CI {r['d_hit_ci'][0]:+.3f}..{r['d_hit_ci'][1]:+.3f})")
    arms = {s.split("=", 1)[0]: load(s.split("=", 1)[1], cells) for s in a.arms}
    for name, d in arms.items():
        for ball in sorted({k[0] for k in d}):
            ks = sorted(k for k in d if k[0] == ball)
            e1, e2 = (np.array([d[k][i] for k in ks]) for i in (0, 1))
            r = out["within"][f"{name}|{ball}"] = ci(e1, e2, rng)
            print(f"{name:9} {ball:9} n {r['n']:3}  p50 {r['p50'][0]:6.1f} -> {r['p50'][1]:6.1f} "
                  f"(Δ {r['d_p50']:+.1f}, CI {r['d_p50_ci'][0]:+.1f}..{r['d_p50_ci'][1]:+.1f})  hit {r['hit'][0]:.3f} -> "
                  f"{r['hit'][1]:.3f} (Δ {r['d_hit']:+.3f}, CI {r['d_hit_ci'][0]:+.3f}..{r['d_hit_ci'][1]:+.3f})")
    names = list(arms)
    for x in names:
        for y in names:
            if x >= y:
                continue
            for ball in sorted({k[0] for k in arms[x]} & {k[0] for k in arms[y]}):
                ks = sorted(k for k in arms[x] if k[0] == ball and k in arms[y])
                if not ks:
                    continue
                r = out["between"][f"{x}-{y}|{ball}"] = ci(np.array([arms[y][k][1] for k in ks]),
                                                         np.array([arms[x][k][1] for k in ks]), rng)
                print(f"2nd throw {x} vs {y} {ball:9} n {r['n']:3}  p50 Δ {r['d_p50']:+.1f} "
                      f"(CI {r['d_p50_ci'][0]:+.1f}..{r['d_p50_ci'][1]:+.1f})  hit Δ {r['d_hit']:+.3f} "
                      f"(CI {r['d_hit_ci'][0]:+.3f}..{r['d_hit_ci'][1]:+.3f})")
    (OUT / a.o).write_text(json.dumps(out, indent=1))
    print(f"-> {OUT / a.o}")


if __name__ == "__main__":
    main()
