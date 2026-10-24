"""The ratio lever's Catch arms side by side (catching/ratioscreen.py outputs): per row and ball the share caught, the
paired gain over the base arm (catching/compare.py paired: bootstrap 95 %), why the lost were lost, and the tracking
error at the plate pooled over the arm's ticks.

    uv run python -m catching.ratioreport design/out/ratio/catch [--base N16] [--json out.json]

Loss taxonomy, the first that holds: drive (catching/trial.py limits broken: speed, saturated, follow, tripped),
tilt cap (off the plate after a tick whose planned tilt the caps clamped: steer_clamps, cert_clamps), off plate (the
rest that reached the plate), other (no contact, hopping at the end, an error).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from .compare import cause, key, paired, wilson
from .ratioscreen import ROWS

E = 1.5  # mm: the operating error (space/error.py ERR)


def kind(t: dict) -> str:
    c = cause(t)
    if c == "caught":
        return c
    if c.startswith("limit:"):
        return "drive"
    if c == "off the plate":
        return "tilt cap" if t.get("steer_clamps", 0) or sum(t.get("cert_clamps", [0, 0])) else "off plate"
    return "other"


def load(root: Path) -> dict:
    """arm -> row -> trials (several files of a row, e.g. the screen and the confirmation, merged by trial key)."""
    out: dict = {}
    for f in sorted(root.glob("*/frontier-*.json")):
        d = json.loads(f.read_text())
        seen = out.setdefault(d["variant"], {}).setdefault(d["row"], {})
        for t in d["trials"]:
            seen.setdefault(key(t), t)
    return {a: {r: list(ts.values()) for r, ts in rows.items()} for a, rows in out.items()}


def pooled(trials: list[dict], which: str) -> dict | None:
    """p50/p95/p99/max (mm) and the share of ticks over E, of the trials' histograms pooled."""
    hs = [t["track"][which] for t in trials if "track" in t]
    if not hs:
        return None
    b = trials[0]["track"]["bin"]
    n = max(len(h) for h in hs)
    tot = np.zeros(n, np.int64)
    for h in hs:
        tot[:len(h)] += h
    cdf = np.cumsum(tot) / tot.sum()
    q = {f"p{p}": float(b * (np.searchsorted(cdf, p / 100) + 1)) for p in (50, 95, 99)}
    over = float(tot[int(round(E / b)):].sum() / tot.sum())
    return {**q, "max": float(b * n), "over_E": over, "ticks": int(tot.sum())}


def report(runs: dict, base: str) -> dict:
    rng = np.random.default_rng(0)
    out: dict = {"rows": [], "track": {}}
    for arm in sorted(runs):
        for row in [r for r in ROWS if r in runs[arm]]:
            for ball in ("golf", "pingpong"):
                ts = [t for t in runs[arm][row] if t["ball"] == ball]
                if not ts:
                    continue
                bs = [t for t in runs.get(base, {}).get(row, []) if t["ball"] == ball]
                ok = sum(not t["lost"] for t in ts)
                out["rows"].append({"arm": arm, "row": row, "ball": ball, "n": len(ts), "caught": ok,
                                    "ci": wilson(ok, len(ts)), "vs_base": paired(bs, ts, rng) if arm != base and bs else None,
                                    "kinds": dict(Counter(kind(t) for t in ts if t["lost"])),
                                    "causes": dict(Counter(cause(t) for t in ts if t["lost"])),
                                    "rpm_max": max((t.get("rpm_max", 0.0) for t in ts), default=0.0)})
        every = [t for r in runs[arm].values() for t in r]
        throws = [t for r, v in runs[arm].items() if r != "drop" for t in v]
        out["track"][arm] = {w: {"all": pooled(every, w), "throws": pooled(throws, w)} for w in ("rim", "origin")}
    return out


def show(res: dict, base: str) -> None:
    print(f"| arm | row | ball | caught | % [95 % CI] | Δ vs {base} [CI] (won −lost) | drive | tilt cap | off plate | other | rpm max |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in res["rows"]:
        v, k = r["vs_base"], r["kinds"]
        d = "" if not v or not v.get("n") else (f"{100 * v['gain']:+.1f} [{100 * v['ci'][0]:+.1f}, {100 * v['ci'][1]:+.1f}] "
                                                f"(+{v['won']} −{v['lost']})")
        print(f"| {r['arm']} | {r['row']} | {r['ball']} | {r['caught']}/{r['n']} | {100 * r['caught'] / r['n']:.1f} "
              f"[{100 * r['ci'][0]:.1f}, {100 * r['ci'][1]:.1f}] | {d} | {k.get('drive', 0)} | {k.get('tilt cap', 0)} | "
              f"{k.get('off plate', 0)} | {k.get('other', 0)} | {r['rpm_max']:.0f} |")
    print("\n| arm | rim p50/p95/p99/max mm (all) | rim > E (all) | rim p95/p99 (throws) | rim > E (throws) | origin p95/p99 |")
    print("|---|---|---|---|---|---|")
    for arm, t in res["track"].items():
        a, th, o = t["rim"]["all"], t["rim"]["throws"], t["origin"]["all"]
        if a is None:
            continue
        thr = "—" if th is None else f"{th['p95']:.2f}/{th['p99']:.2f}"
        print(f"| {arm} | {a['p50']:.2f}/{a['p95']:.2f}/{a['p99']:.2f}/{a['max']:.2f} | {100 * a['over_E']:.2f} % | {thr} | "
              f"{'—' if th is None else f'{100 * th['over_E']:.2f} %'} | {o['p95']:.2f}/{o['p99']:.2f} |")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("root", type=Path)
    ap.add_argument("--base", default="N16")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    res = report(load(a.root), a.base)
    show(res, a.base)
    if a.json:
        a.json.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
