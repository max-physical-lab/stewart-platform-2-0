"""What each variant changes: python tune/report.py DIR… [--all]. Paired with `base` case by case; the A/A spread from the base~SALT runs (the same cases, another draw of the camera's noise).
The rule was written down before the first run (tune/README of the report: TODO/evidence/law-numbers-1225.md): a number matters where a change of a measure is both beyond the A/A spread
(3 σ, and again on other balls) and large enough to care (LARGE)."""
import json, math, sys
from pathlib import Path
import numpy as np

# measure: (how it is read off the runs of a group, what counts as large)
MEASURES = {"rail": ("runs with a rail contact, of 100", 1.0), "ok": ("runs passed, of 100", -3.0), "off": ("mm off target", 1.0), "worst": ("mm, worst", 3.0), "back": ("s to settle", 0.1), "shake": ("deg, 4 to 15 Hz", 0.02)}


def load(files):
    out = {}
    for f in files:
        d = out.setdefault(f.stem, {})
        for line in f.read_text().split("\n"):
            if line:
                v = json.loads(line)
                d[v["g"], v["c"], v["i"]] = v
    return out


def value(v, m):
    if m == "rail":
        return 100.0 * bool(v["rail"])
    if v["void"] is not None:
        return math.nan
    if m == "ok":
        return 100.0 * bool(v["ok"])
    x = v.get(m)
    return math.nan if x is None else float(x)


def table(runs, m):
    """{group: array over the group's cases}"""
    out = {}
    for (g, _, _), v in sorted(runs.items()):
        out.setdefault(g, []).append(value(v, m))
    return {g: np.array(x) for g, x in out.items()}


def main():
    a = [x for x in sys.argv[1:] if x[0] != "-"]
    runs = load(sorted(f for d in a for f in Path(d).glob("*.jsonl")))
    base, salts = runs["base"], [v for k, v in runs.items() if k.startswith("base~")]
    keys = {k for k in base if all(k in s for s in salts)}
    groups = list(dict.fromkeys(k[0] for k in base))
    cut = lambda r: {k: v for k, v in r.items() if k in keys}
    B = {m: table(cut(base), m) for m in MEASURES}
    print("| | " + " | ".join(groups) + " |\n|---|" + "---|" * len(groups))
    aa = {}
    for m in MEASURES:
        all_ = [B[m], *(table(cut(s), m) for s in salts)]
        row = []
        for g in groups:
            means = [np.nanmean(t[g]) if np.isfinite(t[g]).any() else math.nan for t in all_]
            # the spread of a paired difference of two means, from all pairs of draws
            sd = math.sqrt(2) * float(np.std(means, ddof=1)) if len(means) > 1 else math.nan
            aa[m, g] = sd
            row.append(f"{means[0]:.2f} ±{sd:.2f}" if m in ("off", "back", "shake") else f"{means[0]:.1f} ±{sd:.1f}")
        print(f"| {m}: {MEASURES[m][0]} | " + " | ".join(row) + " |")
    print()
    for name, r in runs.items():
        if name == "base" or name.startswith("base~"):
            continue
        said = []
        for m, (_, large) in MEASURES.items():
            t = table(cut(r), m)
            for g in groups:
                if g not in t or len(t[g]) != len(B[m][g]):
                    continue
                d = t[g] - B[m][g]
                d = d[np.isfinite(d)]
                if not len(d):
                    continue
                x, sd = float(d.mean()), max(aa[m, g], float(d.std() / math.sqrt(len(d))) if len(d) > 1 else 0.0, 1e-9)
                if abs(x) >= abs(large) and abs(x) > 3 * sd or "--all" in sys.argv and abs(x) > 2 * sd:
                    said.append((-abs(x) / sd, f"{g} {m} {x:+.2f}{' WORSE' if x * large > 0 else ' better'} ({abs(x) / sd:.0f}σ)"))
        print(f"{name:16} " + ("; ".join(q for _, q in sorted(said)) or "nothing"))


if __name__ == "__main__":
    main()
