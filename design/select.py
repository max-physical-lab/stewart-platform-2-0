"""Plate selection from design studies (design/select.mjs): every valid design
(no plate-caused stop on any ray) against the built plate, worst case over
the poses the design reaches (fullReach; designs without it are left out).

    uv run python -m design.select a.json b.jsonl … [--threshold threshold.json] [--tie 0.02] [--json out.json]

Studies are merged per design (later files win, except that a run without
coverage never hides one with it and a coverage run without the full model
drops the earlier fullReach; coverage reclassified with the current rules;
failed/infeasible results are counted). They must share one built plate
and one ray set. Prints the threshold designs (the smallest collision-free
β per (e, r), design/threshold.py) ranked by Q = J·sMin² — the pick: among
those within --tie of the best Q, the stiffest — and the Pareto designs on
J = min(Kt, Kr), sMin and min(aT, aR), all relative to the built plate.
Files are in design/out (or absolute); --json is written there.
"""

from __future__ import annotations

import json
import sys

from space.jsjson import fixed, number, pretty

from .cli import OUT, _finite, design_key, read_results
from .coverage import COVERAGE, reclassify


def _ray_set(x: dict) -> str:
    return json.dumps([x.get("refine", 3), [[float(fixed(v, 9)) for v in r["dir"]] for r in x["rays"]]])


def rows_of(results: list) -> dict:
    by, bases, sets, failed = {}, {}, set(), 0  # the built plate is kept apart: it may also be a design
    for x in results:
        if x.get("error") or x.get("infeasible"):
            failed += 1
            continue
        m, k = (bases if x["design"].get("baseline") else by), design_key(x["design"])
        prev, y = m.get(k, {}), x
        if x.get("rays"):
            y = reclassify(x)
            sets.add(_ray_set(x))
        elif prev.get("rays"):
            y = {f: v for f, v in x.items() if f not in COVERAGE}
        merged = {**prev, **y}
        if x.get("rays") and not x.get("fullReach"):
            merged.pop("fullReach", None)  # computed on the earlier rays
        m[k] = merged
    if len(sets) > 1:
        raise ValueError(f"studies on {len(sets)} different ray sets (--dirs/--seed/--refine): not comparable")
    built = [x for x in bases.values() if x.get("fullReach")]
    if len(built) != 1:
        raise ValueError(f"studies of {len(built)} different built plates: {', '.join(design_key(x['design']) for x in built)}"
                         if built else "no built-plate baseline with coverage in the studies")
    base, rows = built[0], []
    B = base["fullReach"]
    for x in by.values():
        if not (x.get("valid") and x.get("rays") and x.get("fullReach")):
            continue
        f, d = x["fullReach"], x["design"]
        r = {"design": {"r": d["r"], "beta": d["beta"], "e": d["e"], **({"radius": d["radius"]} if "radius" in d else {})},
             "sMin": x["sMin"], "sMean": x["sMean"], "Kt": f["stiffT"] / B["stiffT"], "Kr": f["stiffR"] / B["stiffR"],
             "aT": f["accT"] / B["accT"], "aR": f["accR"] / B["accR"], "vT": f["velT"] / B["velT"],
             "vR": f["velR"] / B["velR"], "fn": f["natural"], "ir": f["inertia"], "plateRadius": x["plateRadius"]}
        J = min(r["Kt"], r["Kr"])
        rows.append({**r, "J": J, "Q": J * r["sMin"] ** 2 / base["sMin"] ** 2, "dyn": min(r["aT"], r["aR"])})
    return {"rows": rows, "failed": failed, "base": {"design": base["design"], "sMin": base["sMin"], **B}}


def threshold_rows(rows: list, table: list, name: str = "threshold table") -> list:
    """The rows of a threshold table (on the smallest disks: no radius):
    {design, missing} where a row has no data."""
    at = {}
    for r in rows:
        k = design_key(r["design"])
        if k in at:
            raise ValueError(f"two rows for design {k}")
        at[k] = r
    if any(not _finite(t.get("beta")) for t in table):
        raise ValueError(f"{name}: rows without a threshold β")
    if any("radius" in t for t in table):
        raise ValueError(f"{name}: rows with a plate radius; thresholds are on the smallest disks")
    return [at.get(design_key(t)) or {"design": t, "missing": True} for t in table]


def _dominates(b, a, keys) -> bool:
    return (all(b[k] * s >= a[k] * s for k, s in keys)
            and any(b[k] * s > a[k] * s for k, s in keys))


def pareto(rows: list, keys=(("J", 1), ("sMin", 1), ("dyn", 1))) -> list:
    return [a for a in rows if not any(b is not a and _dominates(b, a, keys) for b in rows)]


def _fmt(r: dict) -> str:
    d = r["design"]
    head = f"e{d['e']} r{d['r']} β{d['beta']}" + (f" R{d['radius']}" if d.get("radius") else "")
    return (f"{head:<18}sMin {r['sMin']:.2f} sMean {r['sMean']:.2f} | Kt×{r['Kt']:.2f} Kr×{r['Kr']:.2f}"
            f" | aT×{r['aT']:.2f} aR×{r['aR']:.2f} vT×{r['vT']:.2f} vR×{r['vR']:.2f}"
            f" | fn {r['fn']:.1f} Hz ir {r['ir']:.1f} | R {r['plateRadius']:.0f} | Q {r['Q']:.2f}")


def _args(argv: list) -> dict:
    a = {"files": [], "threshold": None, "json": None, "tie": 0.02}
    i = 0
    while i < len(argv):
        if argv[i] in ("--threshold", "--json"):
            a[argv[i][2:]], i = argv[i + 1], i + 1
        elif argv[i] == "--tie":
            v = argv[i + 1] if i + 1 < len(argv) else None
            try:
                a["tie"] = float(v) if v and v.strip() else float("nan")
            except ValueError:
                a["tie"] = float("nan")
            if not 0 <= a["tie"] < 1:
                raise ValueError(f"--tie {v}: want 0 <= tie < 1")
            i += 1
        elif argv[i].startswith("--"):
            raise ValueError(f"bad argument {argv[i]}")
        else:
            a["files"].append(argv[i])
        i += 1
    if not a["files"]:
        raise ValueError("usage: select.py study.json… [--threshold t.json] [--tie 0.02] [--json out.json]")
    return a


def main(argv: list) -> dict:
    a = _args(argv)
    res = rows_of([x for f in a["files"] for x in read_results(OUT / f)])
    rows, base = res["rows"], res["base"]
    if res["failed"]:
        print(f"{res['failed']} failed or infeasible results left out")
    print(f"built plate r{base['design']['r']:.1f} β{base['design']['beta']:.1f}: sMin {base['sMin']:.2f}"
          f" Kt {base['stiffT']:.1f} N/mm Kr {base['stiffR']:.2f} N·m/° aT {base['accT']:.1f} m/s²"
          f" aR {base['accR']:.0f} rad/s² vT {base['velT']:.2f} m/s fn {base['natural']:.1f} Hz ir {base['inertia']:.1f}")
    out = {"base": base, "rows": rows, "threshold": None, "tie": a["tie"], "pareto": pareto(rows)}
    if a["threshold"]:
        out["threshold"] = threshold_rows(rows, read_results(OUT / a["threshold"]), a["threshold"])
        print("\nthreshold (smallest collision-free β per e, r), by Q = J·sMin²:")
        ranked = sorted((r for r in out["threshold"] if not r.get("missing")), key=lambda r: -r["Q"])
        for r in (x for x in out["threshold"] if x.get("missing")):
            print(f"  e{r['design']['e']} r{r['design']['r']} β{r['design']['beta']}: no full-model data")
        for r in ranked:
            print(f"  {_fmt(r)}")
        best = ranked[0]["Q"] if ranked else 0
        tied = [r for r in ranked if r["Q"] >= (1 - a["tie"]) * best]
        pick = None
        for r in tied:
            if pick is None or r["J"] > pick["J"]:
                pick = r
        out["pick"] = pick
        if pick:
            print(f"\npick: e{pick['design']['e']} r{pick['design']['r']} β{pick['design']['beta']} (Q {pick['Q']:.3f},"
                  f" J {pick['J']:.3f}: stiffest of {len(tied)} within {number(a['tie'] * 100)}% of the best Q {best:.3f}; built plate 1)")
    print(f"\n{len(rows)} valid designs; Pareto on J = min(Kt, Kr), sMin, min(aT, aR) ({len(out['pareto'])}):")
    for r in sorted(out["pareto"], key=lambda r: -r["J"]):
        print(f"  {_fmt(r)}")
    if a["json"]:
        (OUT / a["json"]).write_text(pretty(out, 1), encoding="utf-8")
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
