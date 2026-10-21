"""How well must the real machine's quantities be known for Catch's frontier to hold? (the calibration requirement, Catch)

The frontier (catching/frontier.py) run with ONE of the real machine's quantities off the nominal the host plans with
(catching/worlderr.py `--world`, `--latency`, `--de-scale`), every row paired trial by trial with the unperturbed run of the
same draws (same commit, same products, same level dose). A step is tolerated when the paired change in the share caught
costs at most MARGIN points and is not a significant loss (its 95 % bootstrap interval reaches 0): with 432 paired trials the
interval is ±~2.8 points, so "credibly under MARGIN" would refuse steps that change nothing. The tolerance of a quantity is
the last tolerated step before the first that is not, outward from its nominal; what calibration must reach is about half of
it (the steps are coarse).
Same shape as Balance's (balance/sensitivity.py).

    uv run python -m catching.sensitivity <dir with frontier-*.json …>      # per ball: the rows, then the tolerance table
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

MARGIN = 2.0  # points of the share caught a calibration error may cost
# quantity (as frontier names its output, longest first) -> (nominal, unit, what)
QUANTITIES = {
    "cam_deg": (0.0, "°", "camera mount angle σ"), "cam_mm": (0.0, "mm", "camera mount position σ"),
    "zero": (0.0, "°", "crank zero σ (homing)"), "t_ms": (0.0, "ms", "frame stamp offset"),
    "torque": (1.0, "×", "drive torque ceilings (what-if)"), "j0": (1.0, "×", "rotor inertia J0"),
    "lat": (None, "ms", "camera latency, fixed (nominal: drawn 10–40)"), "de": (1.0, "×", "restitution error scale (±0.05)"),
    "z": (0.0, "mm", "pose-0 height"),
}
_TAG = re.compile(r"-(" + "|".join(QUANTITIES) + r")(-?[0-9.]+)")


def step(name: str) -> tuple[str, float] | None:
    """(quantity, value) of a frontier output's name (frontier-<variant>[-lvS]-<q><v>.json); None: the unperturbed run."""
    hits = _TAG.findall(name.removesuffix(".json"))
    if len(hits) > 1:
        raise ValueError(f"{name}: more than one quantity moved")
    return (hits[0][0], float(hits[0][1])) if hits else None


def _trials(path: Path) -> dict:
    return {(t["h"], t["r"], t["phi"], t["i"]): not t["lost"] for t in json.loads(path.read_text())["trials"]}


def paired(base: dict, row: dict, rng) -> dict:
    keys = sorted(set(base) & set(row))
    if len(keys) != len(base):
        raise ValueError(f"the row has {len(keys)} of the baseline's {len(base)} draws: not the same run")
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
        b = _trials(base[0])
        rows = sorted(((*s, f) for f in files if (s := step(f.name)) is not None), key=lambda r: (r[0], r[1]))
        out += [f"\n{d.name} (baseline {base[0].name}: {100 * np.mean(list(b.values())):.1f} % of {len(b)})",
                "| quantity | step | Δ caught, points [95 %] | won / lost | |", "|---|---|---|---|---|"]
        by: dict = {}
        for q, v, f in rows:
            s = paired(b, _trials(f), rng)
            ok = tolerated(s)
            by.setdefault(q, []).append((v, ok))
            out.append(f"| {QUANTITIES[q][2]} | {v:g} {QUANTITIES[q][1]} | {s['delta']:+.1f} [{s['lo']:+.1f}, {s['hi']:+.1f}] | "
                       f"{s['won']} / {s['lost']} | {'✓' if ok else '✗'} |")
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
    last, first_bad = None, None
    for v, ok in side:
        if not ok:
            first_bad = v
            break
        last = v
    return (f"{last:g} {unit} ✓" if last is not None else "none ✓") + (f"; ✗ {first_bad:g}" if first_bad is not None else "")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("dirs", type=Path, nargs="+")
    print(report(ap.parse_args().dirs))


if __name__ == "__main__":
    main()
