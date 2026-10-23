"""G0's fidelity table from rl/impactrl.py's output: every variant (and the analytic law d) against the full machine
(a) — and every variant against d.

Errors per case: v_n out relative to the reference's; v_t out and ω·r out as a fraction of the incoming contact-point
slip (the friction's quantities; cases with slip < 0.05 m/s left out); slip removal in points; contact time and
penetration relative. A coarse variant's phases (rl/impactrl.py PHASES) give its mean and its spread (max − min of
v_n out over the phases, relative). `over5`: the share of cases with any of |Δv_n|, |Δv_t|, |Δω·r| above 5 %.

    uv run python -m rl.impactrep design/out/rl/g0/rl.json [--ref a|d] [--by vz|plate|ball]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np


def errs(m: dict, ref: dict) -> dict:
    s = ref["slip_in"]
    f = (lambda x: x / s) if s > 0.05 else (lambda x: np.nan)
    return {"dvn": (m["vn_out"] - ref["vn_out"]) / ref["vn_out"], "dvt": f(m["vt_out"] - ref["vt_out"]),
            "dwr": f(m["wr_out"] - ref["wr_out"]), "drem": m["removal"] - ref["removal"],
            "dtc": m["tc_ms"] / ref["tc_ms"] - 1, "dpen": m["pen_mm"] / ref["pen_mm"] - 1}


def _pct(E: list[dict], k: str, absolute: bool) -> float:
    a = np.array([x[k] for x in E], float)
    return float(100 * np.nanmean(np.abs(a) if absolute else a)) if np.isfinite(a).any() else float("nan")


def table(rows: list[dict], ref: str, by: str | None) -> list[str]:
    variants = [k for k in rows[0] if k not in ("case", ref)]
    groups: dict = {}
    for r in rows:
        key = "all" if by is None else f"{by} {r['case'][by]}"
        groups.setdefault(key, []).append(r)
    out = [f"vs {ref}: mean |err| over cases (phase-averaged); spread = max−min of v_n out over the coarse phases",
           f"{'group':14} {'var':5} {'|dvn|%':>7} {'|dvt|%':>7} {'|dwr|%':>7} {'drem pt':>8} {'dtc%':>7} {'dpen%':>7} "
           f"{'spread%':>8} {'over5':>6} {'e':>6} {'rem':>6}"]
    for g, rs in groups.items():
        for v in variants:
            E, spread, over, es, rem = [], [], [], [], []
            for r in rs:
                ms = r[v] if isinstance(r[v], list) else [r[v]]
                ee = [errs(m, r[ref]) for m in ms]
                avg = {k: float(np.nanmean([x[k] for x in ee])) if not all(np.isnan(x[k]) for x in ee) else np.nan for k in ee[0]}
                E.append(avg)
                vn = [m["vn_out"] for m in ms]
                spread.append((max(vn) - min(vn)) / abs(r[ref]["vn_out"]))
                worst = max(float(np.nanmax([abs(x[k]) if not np.isnan(x[k]) else 0.0 for k in ("dvn", "dvt", "dwr")])) for x in ee)
                over.append(worst > 0.05)
                es.append(np.mean([m["e"] for m in ms]))
                rem.append(np.nanmean([m["removal"] for m in ms]) if any(not np.isnan(m["removal"]) for m in ms) else np.nan)
            mabs, mean = (lambda k, E=E: _pct(E, k, True)), (lambda k, E=E: _pct(E, k, False))
            out.append(f"{g:14} {v:5} {mabs('dvn'):7.1f} {mabs('dvt'):7.1f} {mabs('dwr'):7.1f} {mean('drem'):8.1f} "
                       f"{mean('dtc'):7.1f} {mean('dpen'):7.1f} {100 * np.mean(spread):8.1f} {np.mean(over):6.0%} "
                       f"{np.mean(es):6.3f} {np.nanmean(rem):6.3f}")
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("path", type=Path)
    ap.add_argument("--ref", default="a")
    ap.add_argument("--by", default=None)
    a = ap.parse_args(argv)
    rows = json.loads(a.path.read_text())
    print("\n".join(table(rows, a.ref, a.by)))


if __name__ == "__main__":
    main()
