"""How well must the real machine's quantities be known for Return's score to hold? (the calibration requirement, Return)

returning/bench.py run with ONE quantity held off its nominal (`--fix KEY=VALUE`, the others at the nominal the host
plans with, the seeds' other draws as they were), every row paired throw by throw with the sweep's own nominal run
(`--fix level=0`: all at nominal) of the same commit and products. The score is Return's: landing within ZONE of the
target, every throw counted. A step is tolerated as Catch's are (catching/sensitivity.py `tolerated`: it costs at most
MARGIN points and is not a significant loss); a quantity's tolerance is the last tolerated step outward from its nominal
before the first that is not, and what calibration must reach is about half of it (the steps are coarse).

    uv run python -m returning.sensitivity <dir with bench_s_*.json …>   # the rows, then the tolerance table
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from catching.sensitivity import MARGIN, paired, tolerated

from .bench import TOL as PRECISE
from .bench import ZONE
from .pairs import err, key

# quantity -> (nominal, unit, what); the sweep's tags (bench --tag _s_<tag>) -> (quantity, value)
QUANTITIES = {
    "latency": (20.0, "ms", "camera latency"), "px": (0.3, "px", "ball centre noise (rms)"),
    "level": (0.0, "°", "hidden level error per axis (first throw: no level learned yet)"),
    "e": (1.0, "×", "ball restitution"), "mu": (1.0, "×", "ball friction μ"), "tau": (1.0, "×", "ball contact time"),
    "j0": (1.0, "×", "rotor inertia J0"), "kp": (1.0, "×", "servo position gain"), "kv": (1.0, "×", "servo speed gain"),
    "kpkv": (1.0, "×", "servo kp and kv together"), "td": (1.0, "×", "servo delay"),
    "zero": (0.0, "°", "crank homing residual (rms, each crank)"),
}
TAGS = {"lat10": ("latency", 10), "lat30": ("latency", 30), "lat40": ("latency", 40), "lat60": ("latency", 60),
        "px06": ("px", 0.6), "px10": ("px", 1.0), "px15": ("px", 1.5),
        "lv025": ("level", 0.25), "lv05": ("level", 0.5), "lv10": ("level", 1.0), "lv15": ("level", 1.5), "lv25": ("level", 2.5),
        "e095": ("e", 0.95), "e098": ("e", 0.98), "e102": ("e", 1.02), "e105": ("e", 1.05),
        "mu05": ("mu", 0.5), "mu15": ("mu", 1.5), "tau06": ("tau", 0.6), "tau16": ("tau", 1.6),
        "j007": ("j0", 0.7), "j015": ("j0", 1.5), "kp07": ("kp", 0.7), "kp14": ("kp", 1.4), "kv07": ("kv", 0.7),
        "kv14": ("kv", 1.4), "kpkv07": ("kpkv", 0.7), "td05": ("td", 0.5), "td20": ("td", 2.0),
        "z01": ("zero", 0.1), "z03": ("zero", 0.3), "z05": ("zero", 0.5)}


def _errors(path: Path) -> dict:
    return {key(r): err(r) for r in json.loads(path.read_text())["rows"]}


def _within(errors: dict, r: float) -> dict:
    return {k: e <= r for k, e in errors.items()}


def _side(steps: list, nom: float, sign: int, unit: str) -> str:
    """The last tolerated step outward on one side of the nominal (sign ±1), or why there is none."""
    good = dict(steps)
    out = sorted((v for v in good if (v - nom) * sign > 0), key=lambda v: abs(v - nom))
    ok = None
    for v in out:
        if not good[v]:
            return f"{ok:g} {unit}" if ok is not None else f"< {out[0]:g} {unit}"
        ok = v
    return f"≥ {ok:g} {unit} (all tolerated)" if ok is not None else "–"


def report(dirs: list[Path]) -> tuple[str, list]:
    rng = np.random.default_rng(0)
    rows, by = [], {}
    for d in dirs:
        base = [f for f in d.glob("bench_s_nom*.json")]
        if len(base) != 1:
            raise ValueError(f"{d}: {len(base)} nominal runs (want 1)")
        b = _errors(base[0])
        for f in sorted(d.glob("bench_s_*.json")):
            tag = f.stem.removeprefix("bench_s_")
            if tag not in TAGS:
                continue
            q, v = TAGS[tag]
            row = _errors(f)
            s = paired(_within(b, ZONE), _within(row, ZONE), rng)
            p = paired(_within(b, PRECISE), _within(row, PRECISE), rng)
            ok = tolerated(s)
            by.setdefault(q, {})[float(v)] = ok
            rows.append({"quantity": q, "value": v, **s, "tolerated": ok, "precise": p, "base_file": f"{d.name}/{base[0].name}"})
    out = [f"Return: within {ZONE:g} mm, Δ points paired with the sweep's nominal; tolerated: ≥ −{MARGIN:g} points and not a "
           "significant loss; Δ ≤ 100 mm (precise hits, secondary) beside it", "",
           "| quantity | step | Δ points [95 %] | won / lost | | Δ ≤ 100 mm [95 %] |", "|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["quantity"], r["value"])):
        out.append(f"| {QUANTITIES[r['quantity']][2]} | {r['value']:g} {QUANTITIES[r['quantity']][1]} | {r['delta']:+.1f} "
                   f"[{r['lo']:+.1f}, {r['hi']:+.1f}] | {r['won']} / {r['lost']} | {'ok' if r['tolerated'] else '**not**'} | "
                   f"{r['precise']['delta']:+.1f} [{r['precise']['lo']:+.1f}, {r['precise']['hi']:+.1f}] |")
    out += ["", "| quantity | nominal | tolerated below | tolerated above |", "|---|---|---|---|"]
    for q, steps in by.items():
        nom, unit, what = QUANTITIES[q]
        st = sorted(steps.items())
        out.append(f"| {what} | {nom:g} {unit} | {_side(st, nom, -1, unit)} | {_side(st, nom, 1, unit)} |")
    return "\n".join(out), rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", type=Path, help="directories of one sweep each (its bench_s_nom*.json and rows)")
    ap.add_argument("-o", type=Path, default=None, help="the rows as JSON")
    a = ap.parse_args()
    text, rows = report(a.dirs)
    print(text)
    if a.o:
        a.o.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
