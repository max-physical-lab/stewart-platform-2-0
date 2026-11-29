"""The crank rig's tracking-error gate (X63 ①): HOLD_ERR for a held leg, RAMP_ERR for a moving one, derived from real runs.

    T_hold = 2 * q99(per-run max of |e| over the held legs)     T_ramp = 2 * q99(per-run max of |e| over the moving legs)

with e = read - command shifted by the run's own lag (host/tapestat.stat, the per-leg rule), held = commanded speed below HELD_DEG_S.
The derived values live in host/crankrig/errgate.json, written by `uv run python -m host.crankrig.errgate derive RUN.jsonl ...`, with
the provenance list (run names), the scope and the per-run maxima. False positives: by construction about 1 % of runs per gate; on the
196 runs they were derived from, 0 held and 1 moving run exceeded the new values (docs/unify-plan/17-limits.md rows 10, 35).

SCOPE: these runs had no external load (no ball, nobody touching the plate). Outside that scope, or with no derived file, the CURRENT
values (4 deg) stand. The envelope modes (ball, catch, rally) are another scope: they keep CURRENT until their own runs are derived.
"""

from __future__ import annotations

import datetime
import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

CURRENT = {"hold": 4.0, "ramp": 4.0}  # the values before the derivation: the fallback
HELD_DEG_S = 0.5  # a leg commanded slower than this is held
SCOPE = "no-external-load"
ENVELOPE_MODES = ("ball", "catch", "rally")
DATA = Path(__file__).with_name("errgate.json")
SCHEMA = "sp2.errgate/1"
MIN_RUNS = 100  # a q99 over fewer runs is a single run's maximum


def scope_of(mode: str | None) -> str:
    """The validity scope a run's mode belongs to."""
    return "envelope" if mode in ENVELOPE_MODES else SCOPE


@lru_cache(maxsize=None)
def _file(path: str) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # a broken file is no file: the current values stand
    return d if d.get("schema") == SCHEMA and d.get("scope") == SCOPE else None


def thresholds(scope: str = SCOPE, path: str | Path = DATA) -> dict:
    """{"hold", "ramp", "source"}: the derived values inside their scope; the CURRENT values outside it or without a file."""
    d = _file(str(path))
    if scope != SCOPE or d is None:
        return {"hold": CURRENT["hold"], "ramp": CURRENT["ramp"], "source": "current"}
    return {"hold": float(d["hold"]), "ramp": float(d["ramp"]), "source": "derived"}


def run_maxima(t, cmd, read) -> tuple[float, float] | None:
    """(held max |e|, moving max |e|) of one run, deg; None when its lag is not identifiable (no leg moves fast enough)."""
    from host import tapestat  # the delay's one computation

    t, cmd, read = np.asarray(t, float), np.asarray(cmd, float), np.asarray(read, float)
    s = tapestat.stat(t, cmd, read)
    if s.get("delay_ms") is None:
        return None
    lag = s["delay_ms"] / 1e3
    e = np.stack([read[:, i] - np.interp(t - lag, t, cmd[:, i]) for i in range(6)], 1)
    v = np.abs(np.gradient(cmd, t, axis=0))
    held = v < HELD_DEG_S
    return (float(np.abs(e[held]).max()) if held.any() else 0.0, float(np.abs(e[~held]).max()) if (~held).any() else 0.0)


def read_ticks(path: str | Path):
    """(t, commanded, read) of a run file's ticks that carry a command."""
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    tk = [x for x in rows if x.get("kind") == "tick" and x.get("theta_cmd") is not None]
    return ([x["t"] for x in tk], [x["theta_cmd"] for x in tk], [x["theta_read"] for x in tk])


def derive(paths, out: Path = DATA, machine: str | None = None) -> dict:
    """Write the derived file from run files (jsonl ticks). Raises if fewer than MIN_RUNS runs have an identifiable lag."""
    names, holds, ramps = [], [], []
    for p in paths:
        m = run_maxima(*read_ticks(p))
        if m is None:
            continue
        names.append(Path(p).name.removesuffix(".jsonl"))
        holds.append(m[0])
        ramps.append(m[1])
    if len(names) < MIN_RUNS:
        raise ValueError(f"{len(names)} runs with an identifiable lag: need {MIN_RUNS} for a q99")
    hold = 2 * float(np.quantile(holds, 0.99))
    ramp = 2 * float(np.quantile(ramps, 0.99))
    doc = {
        "schema": SCHEMA, "scope": SCOPE,
        "scope_note": "runs with no external load: no ball, nobody touching the plate. Other modes keep the CURRENT values until derived.",
        "method": "T = 2 * q99 over runs of the per-run max |e| (held: commanded speed < 0.5 deg/s; moving: the rest); e = read - command at the run's lag (tapestat.stat)",
        "formula": {"hold": "2 * q99(held max |e| per run)", "ramp": "2 * q99(moving max |e| per run)"},
        "fp_per_run": "~0.01 by construction (q99); observed at derivation: see per_run",
        "current": CURRENT, "hold": hold, "ramp": ramp,
        "n_runs": len(names), "machine": machine, "created": datetime.date.today().isoformat(),
        "provenance": names,
        "per_run": {n: [round(h, 6), round(r, 6)] for n, h, r in zip(names, holds, ramps)},
        "q99": {"hold_max": float(np.quantile(holds, 0.99)), "ramp_max": float(np.quantile(ramps, 0.99))},
    }
    Path(out).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    _file.cache_clear()
    return doc


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m host.crankrig.errgate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("derive", help="write errgate.json from run files")
    d.add_argument("runs", nargs="+")
    d.add_argument("--out", default=str(DATA))
    d.add_argument("--machine", default=None)
    a = ap.parse_args(argv)
    doc = derive(a.runs, Path(a.out), a.machine)
    print(f"hold {doc['hold']:.3f} deg, ramp {doc['ramp']:.3f} deg from {doc['n_runs']} runs -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
