"""Frontier runs side by side (catching/frontier.py outputs): the share caught with its CI, the paired
gain over a base variant, why the lost ones were lost, and the map by height and distance.

    uv run python -m catching.compare <frontier-*.json or dirs …> [--base today] [--json out.json]

Every variant runs the same draws (catching/frontier.py: the seed is the point's and the trial's), so a
trial is matched across variants by (ball, h, r, φ, i, its seed) and the gain's CI is the paired bootstrap's (95 %,
B resamples of the matched trials). The share's CI is Wilson's. A lost trial's cause, the first that holds:
error (the run raised), the drives' limits (catching/trial.py limits: speed, saturated, follow, tripped),
no contact, hopping at the end (still in flights the planner would plan), else off the plate.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

B = 4000  # bootstrap resamples
Z = 1.959964  # 95 %


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p, d = k / n, 1 + Z * Z / n
    c, h = (p + Z * Z / (2 * n)) / d, Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def load(paths: list[Path]) -> dict[str, list[dict]]:
    """variant (with -hold) -> trials, every file under the paths, each trial (key) once: the same variant from two
    runs (two commits' directories) keeps the first path's and says so, else n doubles and the CI narrows."""
    files = [f for p in paths for f in (sorted(p.rglob("frontier-*.json")) if p.is_dir() else [p])]
    out: dict[str, dict[tuple, dict]] = {}
    for f in files:
        d = json.loads(f.read_text())
        name = re.sub(r"\.\d+of\d+$", "", f.stem.removeprefix("frontier-"))  # (a shard's ".iofk" merged)
        seen = out.setdefault(name, {})
        dup = sum(key(t) in seen for t in d["trials"])
        if dup:
            print(f"compare: {f}: {dup} of {len(d['trials'])} trials of {name} already loaded: kept the first", file=sys.stderr)
        for t in d["trials"]:
            seen.setdefault(key(t), t)
    return {name: list(ts.values()) for name, ts in out.items()}


def key(t: dict) -> tuple:
    return t["ball"], t["h"], t["r"], t["phi"], t["i"], t["seed"], t.get("vh", 0.0), t.get("psi", 180.0)  # (the trial's
    # seed: runs with another --seed add draws; a throw's speed and direction: another trial of the same draw)


def cause(t: dict) -> str:
    if not t["lost"]:
        return "caught"
    if "error" in t:
        return "error"
    if t.get("violated"):
        return "limit:" + "+".join(t["violated"])
    if "first_v_rel" not in t:
        return "no contact"
    if t.get("landing") is None:
        return "hopping at the end"
    return "off the plate"


def paired(a: list[dict], b: list[dict], rng: np.random.Generator) -> dict:
    """b − a over the trials both ran: the gain in the share caught, its bootstrap CI, wins and losses."""
    ka = {key(t): not t["lost"] for t in a}
    both = [(ka[key(t)], not t["lost"]) for t in b if key(t) in ka]
    if not both:
        return {"n": 0}
    x = np.array(both, float)
    d = x[:, 1] - x[:, 0]
    boot = d[rng.integers(0, d.size, (B, d.size))].mean(1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {"n": int(d.size), "gain": float(d.mean()), "ci": [float(lo), float(hi)],
            "won": int((d > 0).sum()), "lost": int((d < 0).sum())}


def row(name: str, ts: list[dict], base: list[dict] | None, rng: np.random.Generator) -> dict:
    ok = [t for t in ts if not t["lost"]]
    lo, hi = wilson(len(ok), len(ts))

    def med(k):
        v = [t[k] for t in ok if t.get(k) is not None]
        return None if not v else float(np.median(v))
    return {"variant": name, "n": len(ts), "caught": len(ok), "ci": [lo, hi],
            "causes": dict(Counter(cause(t) for t in ts if t["lost"]).most_common()),
            "rest_med": med("rest"), "tilt_med": med("tilt_max"), "impulse_med": med("impulse_max"),
            "rpm_max": max((t.get("rpm_max", 0.0) for t in ts), default=0.0),
            "vs_base": None if base is None else paired(base, ts, rng)}


def grid(ts: list[dict]) -> dict:
    """(h, r) -> [caught, n] over φ and the draws."""
    g: dict = {}
    for t in ts:
        c = g.setdefault((t["h"], t["r"]), [0, 0])
        c[0] += not t["lost"]
        c[1] += 1
    return g


def fmt(r: dict) -> str:
    vs = r["vs_base"]
    gain = "" if not vs or not vs.get("n") else \
        f"{100 * vs['gain']:+.1f} [{100 * vs['ci'][0]:+.1f}, {100 * vs['ci'][1]:+.1f}] (+{vs['won']} −{vs['lost']})"
    def f(x, d=2):
        return "—" if x is None else f"{x:.{d}f}"
    causes = ", ".join(f"{k} {v}" for k, v in r["causes"].items())
    return (f"| {r['variant']} | {r['caught']}/{r['n']} | {100 * r['caught'] / max(r['n'], 1):.1f} "
            f"[{100 * r['ci'][0]:.1f}, {100 * r['ci'][1]:.1f}] | {gain} | {f(r['rest_med'])} | {f(r['tilt_med'], 1)} "
            f"| {f(r['impulse_med'], 3)} | {r['rpm_max']:.0f} | {causes} |")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("paths", type=Path, nargs="+")
    ap.add_argument("--base", default="default")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    runs = load(a.paths)
    rng = np.random.default_rng(0)
    out: dict = {}
    for ball in sorted({t["ball"] for ts in runs.values() for t in ts}):
        by = {v: [t for t in ts if t["ball"] == ball] for v, ts in runs.items()}
        by = {v: ts for v, ts in by.items() if ts}
        base = by.get(a.base)
        rows = [row(v, ts, None if v == a.base else base, rng) for v, ts in sorted(by.items())]
        print(f"\n## {ball}\n\n| variant | caught | % [95 % CI] | vs {a.base}: Δ% [CI] (won −lost) | rest s | tilt° "
              "| impulse N·s | rpm max | lost: why |\n|---|---|---|---|---|---|---|---|---|")
        for r in rows:
            print(fmt(r))
        maps = {v: grid(ts) for v, ts in by.items()}
        hs, rs = sorted({h for h, _ in next(iter(maps.values()))}), sorted({r for _, r in next(iter(maps.values()))})
        for v, g in sorted(maps.items()):
            print(f"\n{ball} {v}: caught/n by h (rows, mm) × r (cols, mm)\n\n| h \\ r | " + " | ".join(f"{r:g}" for r in rs)
                  + " |\n" + "|---" * (len(rs) + 1) + "|")
            for h in hs:
                print(f"| {h:g} | " + " | ".join("{}/{}".format(*g.get((h, r), (0, 0))) for r in rs) + " |")
        out[ball] = {"rows": rows, "maps": {v: {f"{h:g},{r:g}": c for (h, r), c in g.items()} for v, g in maps.items()}}
    if a.json:
        a.json.write_text(json.dumps(out, indent=1))
        print(f"\n-> {a.json}")


if __name__ == "__main__":
    main()
