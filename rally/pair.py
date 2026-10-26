"""Two bench runs on the same seeds, paired (docs/rally.md tables): failures (Clopper–Pearson 95 %), rallies dead before their
first wall hit, the next contact's rms with a seed bootstrap, the paired difference of the pooled rms, tick p99.

    uv run python -m rally.pair BEFORE.json[,MORE.json] AFTER.json[,MORE.json] [--label NAME]

A comma joins runs of one arm (shards of the held-out seeds). Seeds in only one side are dropped from the pairing.
"""

from __future__ import annotations

import argparse
import json

import numpy as np
from scipy.stats import beta

from .sensitivity import CENSORED


def load(spec: str, serves: str = "all") -> dict[tuple[int, int], dict]:
    """Rows by (seed, serve): a session's rows (rally/session.py) are one per serve, a lone rally's serve 0. `serves`:
    "first" the sessions' first serves only, "later" the others, "all"."""
    rows: dict[tuple[int, int], dict] = {}
    for path in spec.split(","):
        for r in json.load(open(path))["rows"]:
            k = r.get("serve_n", 0)
            if serves == "all" or (serves == "first") == (k == 0):
                rows[(r["seed"], k)] = r
    return rows


def cp(k: int, n: int) -> tuple[float, float]:
    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return lo, hi


def nexts(r: dict) -> np.ndarray:
    return np.array([np.hypot(*h["next"]) for h in r.get("per_hit", []) if h.get("next") is not None])


def pooled(rows: list[dict]) -> float:
    x = np.concatenate([nexts(r) ** 2 for r in rows] or [np.zeros(0)])
    return float(np.sqrt(x.mean())) if x.size else float("nan")


def boot(a: list[dict], b: list[dict], n: int = 2000) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float, float]]:
    rng = np.random.default_rng(0)
    sa = [nexts(r) ** 2 for r in a]
    sb = [nexts(r) ** 2 for r in b]

    def rms(parts, idx):
        x = np.concatenate([parts[i] for i in idx])
        return float(np.sqrt(x.mean()))

    ra, rb, d = [], [], []
    for _ in range(n):
        idx = rng.integers(0, len(a), len(a))
        ra.append(rms(sa, idx))
        rb.append(rms(sb, idx))
        d.append(rb[-1] - ra[-1])
    q = lambda v: (float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5)))  # noqa: E731
    dm = rms(sb, range(len(a))) - rms(sa, range(len(a)))
    return q(ra), q(rb), (dm, *q(d))


def summarize(rows: list[dict]) -> dict:
    fails = [r for r in rows if r["end"] not in CENSORED]
    first = [r for r in rows if r["end"] not in CENSORED and r["hits"] == 0]
    p99 = [r["step_us_p99"] for r in rows if "step_us_p99" in r]
    return {"n": len(rows), "fail": len(fails), "ci": cp(len(fails), len(rows)), "first": len(first),
            "first_seeds": [r["seed"] for r in first], "ends": sorted({(r["seed"], r["end"]) for r in fails}),
            "viol": sum(r.get("violations", 0) for r in rows), "faults": sum(r.get("faults_n", 0) for r in rows),
            "p99": float(np.median(p99)) if p99 else float("nan"), "p99max": float(max(p99)) if p99 else float("nan"),
            "rest": [r.get("rest") for r in rows if r.get("rest")]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("--label", default="")
    ap.add_argument("--serves", choices=("all", "first", "later"), default="all",
                    help="of a session's rows (bench --session): its first serves, or the later ones")
    a = ap.parse_args()
    x, y = load(a.before, a.serves), load(a.after, a.serves)
    seeds = sorted(set(x) & set(y))
    xa, ya = [x[s] for s in seeds], [y[s] for s in seeds]
    sx, sy = summarize(xa), summarize(ya)
    (lo_a, hi_a), (lo_b, hi_b), (dm, dlo, dhi) = boot(xa, ya)
    print(f"== {a.label} n={len(seeds)} (seeds {seeds[0]}..{seeds[-1]})")
    for name, s, rows, ci in (("before", sx, xa, (lo_a, hi_a)), ("after ", sy, ya, (lo_b, hi_b))):
        print(f"  {name}: fail {s['fail']}/{s['n']} [{100 * s['ci'][0]:.0f}-{100 * s['ci'][1]:.0f} %]  dead-before-first-hit {s['first']} "
              f"{s['first_seeds']}  next rms {pooled(rows):.2f} [{ci[0]:.2f}-{ci[1]:.2f}]  viol {s['viol']}  faults {s['faults']}  "
              f"tick p99 med {s['p99']:.0f} max {s['p99max']:.0f} us  ends {s['ends']}")
    print(f"  paired rms diff (after-before) {dm:+.2f} [{dlo:+.2f}, {dhi:+.2f}] mm")
    if any(sy["rest"]):
        tot = {k: sum(r[k] for r in sy["rest"]) for k in sy["rest"][0]}
        print(f"  rest stats (after): {tot}")


if __name__ == "__main__":
    main()
