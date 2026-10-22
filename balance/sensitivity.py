"""How well must the real machine's quantities be known for the sim score to hold? (the calibration requirement, Balance)

The Monte Carlo of balance/montecarlo.py (the same draws), repeated with ONE quantity of the truth moved off the nominal the host
plans with (balance/perturb.py), each row paired trial by trial with the unperturbed run in the same job. A row is tolerated when
nothing is lost, every trial still settles, the settling time's paired median rises by ≤ MEDIAN_S and its p90 over the trials by
≤ P90_S. The tolerance of a quantity is the largest tolerated step on each side, taken from GRID's ladder; what the identification
must reach is about half of it (the sweep's steps are coarse).

    sh tools/lane.sh 12 uv run python -m balance.sensitivity run --group servo -n 400 -j 12 -o design/out/limits/sens_servo
    uv run python -m balance.sensitivity report design/out/limits/sens_*      # the tolerance table
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from space.cores import count, workers

from . import montecarlo as MC
from .scenarios import ROOT

MEDIAN_S, P90_S = 0.05, 0.10  # s: the paired median and the p90 of the settling time may rise this much
# group -> {quantity: [levels]}: a level is the perturb text ('k=v', balance/perturb.py) or, for `level`, the hidden level range (deg)
GRID: dict[str, dict[str, list]] = {
    "servo": {"kp": [0.7, 1.3], "kv": [0.7, 1.3], "td": [2.0, 4.0], "j0": [0.5, 2.0]},
    "ball": {"ball_k": [0.85, 1.15], "ball_mass": [0.8, 1.2], "roll": [3.0, 10.0]},
    # (first pass, 400 trials each: cam_mm 2 → 2 unsettled, 5 → 241, 10 → 400; cam_deg 0.5 → 2, 1.5 → 253, 3 → 400; level .5 ok, 3 → 33, 5 → 243;
    # a row where most trials are lost runs to the time limit, so the rungs above the edge are not run again)
    "camera": {"cam_mm": [0.5, 1.0, 2.0], "cam_deg": [0.1, 0.25, 0.5]},
    "stamp": {"stamp_ms": [-10.0, 10.0, 25.0]},
    "level": {"level": [1.0, 2.0]},
}


def rows(group: str) -> list[tuple[str, float | None, str, float]]:
    """(quantity, level, perturb text, hidden level range) per row; the first is the unperturbed run."""
    out: list[tuple[str, float | None, str, float]] = [("base", None, "", MC.LEVEL)]
    for q, levels in GRID[group].items():
        for v in levels:
            out.append((q, v, "" if q == "level" else f"{q}={v:g}", v if q == "level" else MC.LEVEL))
    return out


def job(args) -> dict:
    i, case, ball, cam, perturb = args
    MC._laws["perturb"] = MC.parse(perturb)
    m, _ = MC.run(case, ball, camera=cam, kf=MC._laws["kf"], control=MC._laws["control"], seed=i, perturb=MC._laws["perturb"])
    return {"i": i, "kind": case["kind"], "ball": ball, **m}


def _q(x: np.ndarray, q: float) -> float | None:
    """The q-th percentile; None where nothing settled (a row so far off that no trial settles has no times to summarise)."""
    return float(np.percentile(x, q)) if len(x) else None


def _f(x: float | None, fmt: str) -> str:
    return "   -" if x is None else format(x, fmt)


def paired(base: list[dict], trials: list[dict]) -> dict:
    """The row against the base, trial by trial (same i)."""
    by = {t["i"]: t for t in base}
    lost = sum(t["lost"] or t["settle"] is None for t in trials)
    both = [(by[t["i"]]["settle"], t["settle"]) for t in trials
            if t["i"] in by and not by[t["i"]]["lost"] and by[t["i"]]["settle"] is not None and not t["lost"] and t["settle"] is not None]
    d = np.array([b - a for a, b in both])
    st = np.array([t["settle"] for t in trials if not t["lost"] and t["settle"] is not None])
    return {"n": len(trials), "unsettled": int(lost), "settle_median": _q(st, 50), "settle_p90": _q(st, 90),
            "paired_median": _q(d, 50), "paired_mean": float(d.mean()) if len(d) else None, "paired_p90": _q(d, 90)}


def tolerated(stat: dict, ref: dict) -> bool:
    if stat["paired_median"] is None or stat["settle_p90"] is None:
        return False
    return (stat["unsettled"] <= ref["unsettled"] and stat["paired_median"] <= MEDIAN_S
            and stat["settle_p90"] - ref["settle_p90"] <= P90_S)


def run(group: str, n: int, j: int, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    res = []
    base: list[dict] = []
    with ProcessPoolExecutor(j, initializer=MC._init, initargs=("", "", "command", "")) as ex:
        for q, v, text, lvl in rows(group):
            rng = np.random.default_rng(0)
            jobs = [(i, *MC.draw(rng, level=lvl), text) for i in range(n)]
            trials = list(ex.map(job, jobs, chunksize=1))
            if q == "base":
                base = trials
            stat = paired(base, trials)
            res.append({"quantity": q, "level": v, "perturb": text, "hidden_level": lvl, **stat})
            ref = res[0]
            print(f"{q:10} {'' if v is None else v:>6}  unsettled {stat['unsettled']:3}  settle med {_f(stat['settle_median'], '.2f')} p90 "
                  f"{_f(stat['settle_p90'], '.2f')}  paired med {_f(stat['paired_median'], '+.3f')} p90 {_f(stat['paired_p90'], '+.3f')}  "
                  f"{'ok' if tolerated(stat, ref) else 'OUT'}", flush=True)
    rep = {"group": group, "n": n, "median_s": MEDIAN_S, "p90_s": P90_S, "rows": res}
    (out / "sensitivity.json").write_text(json.dumps(rep, indent=1))
    return rep


def report(dirs: list[Path]) -> str:
    lines = ["| quantity | steps run (tolerated ✓ / out ✗) | largest tolerated | smallest out |", "|---|---|---|---|"]
    for d in dirs:
        rep = json.loads((d / "sensitivity.json").read_text())
        ref = rep["rows"][0]
        by: dict = {}
        for r in rep["rows"][1:]:
            by.setdefault(r["quantity"], []).append((r["level"], tolerated(r, ref)))
        for q, lv in by.items():
            ok = [v for v, t in lv if t]
            bad = [v for v, t in lv if not t]
            lines.append(f"| {q} | " + ", ".join(f"{v:g}{'✓' if t else '✗'}" for v, t in lv)
                         + f" | {'—' if not ok else f'{max(ok, key=abs):g}'} | {'—' if not bad else f'{min(bad, key=abs):g}'} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--group", required=True, choices=list(GRID))
    r.add_argument("-n", type=int, default=400)
    r.add_argument("-j", "--workers", dest="j", type=count, default=None)
    r.add_argument("-o", "--out", type=Path, default=ROOT / "design" / "out" / "limits" / "sensitivity")
    p = sub.add_parser("report")
    p.add_argument("dirs", nargs="+", type=Path)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.group, a.n, a.j or workers(), a.out)
    else:
        print(report(a.dirs))


if __name__ == "__main__":
    main()
