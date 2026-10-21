"""How well must the real machine's quantities be known for Catch's frontier to hold? (the calibration requirement, Catch)

The frontier (catching/frontier.py) run with ONE of the real machine's quantities off the nominal the host plans with
(catching/worlderr.py `--world`, `--latency`, `--de-scale`), every row paired trial by trial with the unperturbed run of the
same draws (same commit, same products, same level dose). A step is tolerated when the paired change in the share caught
costs at most MARGIN points and is not a significant loss (its 95 % bootstrap interval reaches 0): with 432 paired trials the
interval is ±~2.8 points, so "credibly under MARGIN" would refuse steps that change nothing. The tolerance of a quantity is
the last tolerated step before the first that is not, outward from its nominal; what calibration must reach is about half of
it (the steps are coarse). No multiplicity control across the ~30 rows: conservative, as the walk stops at the first ✗ (a
tolerated step past it is shown as non-monotone, not taken). Rows pair strictly: the same trials (ball, point, draw) and the
same run header but for the quantity moved. A trial that raised (frontier's `error`: counted lost there) in either run is
dropped from the pair and counted; a row with more such trials than its baseline by over FAILED_SHARE of them is a broken
run and refused (sporadic ones were a planner bug, catching/steer.py _rates_ok's asin, fixed after 7116811d). Same shape
as Balance's (balance/sensitivity.py).

    uv run python -m catching.sensitivity <dir with frontier-*.json …>      # per ball: the rows, then the tolerance table
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

MARGIN = 2.0  # points of the share caught a calibration error may cost
FAILED_SHARE = 0.01  # a row may have this share of its trials raise beyond its baseline's before it is a broken run
# quantity (as frontier names its output, longest first) -> (nominal, unit, what)
QUANTITIES = {
    "cam_deg": (0.0, "°", "camera mount angle σ"), "cam_mm": (0.0, "mm", "camera mount position σ"),
    "zero": (0.0, "°", "crank zero σ (homing)"), "t_ms": (0.0, "ms", "frame stamp offset"),
    "torque": (1.0, "×", "drive torque ceilings (what-if)"), "j0": (1.0, "×", "rotor inertia J0"),
    "lat": (None, "ms", "camera latency, fixed (nominal: drawn 10–40)"), "de": (1.0, "×", "restitution error scale (±0.05)"),
    "z": (0.0, "mm", "pose-0 height"),
}
_TAG = re.compile(r"-(" + "|".join(QUANTITIES) + r")(-?[0-9.]+)")
_SHARD = re.compile(r"\.\d+of\d+\.json$")
HEADER = ("variant", "seed", "hold", "level_scale")  # a row's and its baseline's must agree (frontier's output header)


def step(name: str) -> tuple[str, float] | None:
    """(quantity, value) of a frontier output's name (frontier-<variant>[-lvS]-<q><v>.json); None: the unperturbed run."""
    if _SHARD.search(name):
        raise ValueError(f"{name}: a shard: merge shards first (tools/shardmerge.py)")
    hits = _TAG.findall(name.removesuffix(".json"))
    if len(hits) > 1:
        raise ValueError(f"{name}: more than one quantity moved")
    return (hits[0][0], float(hits[0][1])) if hits else None


def load(path: Path) -> tuple[dict, dict, set]:
    """(header, {(ball, h, r, φ, i): caught}, the keys of the trials that raised) of a frontier output. The header:
    frontier's, the trials' planner and throw (vh, psi) beside it."""
    data = json.loads(path.read_text())
    trials = data["trials"]
    head = {k: data.get(k) for k in HEADER}
    for k in ("planner", "vh", "psi"):
        head[k] = sorted({str(t.get(k)) for t in trials})
    key = lambda t: (t["ball"], t["h"], t["r"], t["phi"], t["i"])  # noqa: E731
    return head, {key(t): not t["lost"] for t in trials}, {key(t) for t in trials if "error" in t}


def paired(base: dict, row: dict, rng) -> dict:
    if not base:
        raise ValueError("an empty baseline: no trials to pair")
    if set(row) != set(base):
        raise ValueError(f"the row's trials are not the baseline's ({len(set(row) & set(base))} shared of {len(base)} and "
                         f"{len(row)}): not the same draws")
    keys = sorted(base)
    a = np.array([base[k] for k in keys], float)
    d = np.array([row[k] for k in keys], float) - a
    boot = d[rng.integers(0, d.size, (4000, d.size))].mean(1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {"n": d.size, "base": float(a.mean()), "delta": float(100 * d.mean()), "lo": float(100 * lo), "hi": float(100 * hi),
            "won": int((d > 0).sum()), "lost": int((d < 0).sum())}


def tolerated(s: dict) -> bool:
    return s["delta"] >= -MARGIN and s["hi"] >= 0.0


def report(dirs: list[Path]) -> str:
    rng = np.random.default_rng(0)
    out = []
    for d in dirs:
        files = sorted(d.glob("frontier-*.json"))
        base = [f for f in files if step(f.name) is None]
        if len(base) != 1:
            raise ValueError(f"{d}: {len(base)} unperturbed runs (want 1)")
        head, b, b_err = load(base[0])
        rows = sorted(((*s, f) for f in files if (s := step(f.name)) is not None), key=lambda r: (r[0], r[1]))
        out += [f"\n{d.name} (baseline {base[0].name}: {100 * np.mean(list(b.values())):.1f} % of {len(b)})",
                f"(failed trials {len(b_err)}; a failed trial in either run leaves its pair)", "| quantity | step | Δ caught, points [95 %] | won / lost | failed | |",
                "|---|---|---|---|---|---|"]
        by: dict = {}
        for q, v, f in rows:
            h, r, err = load(f)
            if h != head:
                raise ValueError(f"{f.name}: its run is not the baseline's ({ {k: (head[k], h[k]) for k in h if h[k] != head[k]} })")
            if len(err) - len(b_err) > FAILED_SHARE * len(b):
                raise ValueError(f"{f.name}: {len(err)} failed trials, the baseline {len(b_err)}: a broken run, not a calibration error")
            drop = err | b_err
            s = paired({k: v for k, v in b.items() if k not in drop}, {k: v for k, v in r.items() if k not in drop}, rng)
            ok = tolerated(s)
            by.setdefault(q, []).append((v, ok))
            out.append(f"| {QUANTITIES[q][2]} | {v:g} {QUANTITIES[q][1]} | {s['delta']:+.1f} [{s['lo']:+.1f}, {s['hi']:+.1f}] | "
                       f"{s['won']} / {s['lost']} | {len(err)} | {'✓' if ok else '✗'} |")
        out += ["", f"tolerance (the last tolerated step outward from the nominal, then ✗ the first that was not; Δ ≥ −{MARGIN:g} "
                "points and no significant loss):",
                "| quantity | below nominal | above nominal |", "|---|---|---|"]
        for q, steps in by.items():
            nom = QUANTITIES[q][0]
            out.append(f"| {QUANTITIES[q][2]} | {_side(steps, nom, -1, QUANTITIES[q][1])} | {_side(steps, nom, 1, QUANTITIES[q][1])} |")
    return "\n".join(out)


def _side(steps: list, nom: float | None, sign: int, unit: str) -> str:
    """Outward from nom on one side: the last tolerated step before the first that is not (a fixed latency has no nominal
    on its axis: every step, in order)."""
    side = sorted(steps) if nom is None else sorted((s for s in steps if sign * (s[0] - nom) > 0), key=lambda s: abs(s[0] - nom))
    if nom is None and sign < 0 or not side:
        return "—"
    last, first_bad, later = None, None, []
    for v, ok in side:
        if first_bad is not None:
            later += [v] if ok else []
        elif not ok:
            first_bad = v
        else:
            last = v
    text = (f"{last:g} {unit} ✓" if last is not None else "none ✓") + (f"; ✗ {first_bad:g}" if first_bad is not None else "")
    return text + (f" (non-monotone: ✓ at {', '.join(f'{v:g}' for v in later)})" if later else "")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("dirs", type=Path, nargs="+")
    print(report(ap.parse_args().dirs))


if __name__ == "__main__":
    main()
