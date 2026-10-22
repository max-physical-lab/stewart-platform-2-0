"""The roadmap's Monte Carlo gates (docs/catching.md §4) for the host's catch.

Each trial (catching/trial.py: the host alone sees the ball) draws, uniform:
- the drop: within DROP's r of the center, each sideways velocity component
  within ±DROP v/√2 (balance/scenarios.py), the height of the stage;
- the ball, golf or ping-pong, its true e ±0.05, μ ±50 %, Cd ±20 % (the host
  plans with the nominal ball);
- the camera: latency 10–40 ms, pixel noise 0.2–1.0 px, diameter noise the same;
- the hidden level error, roll and pitch each within ±1.5°.

Stages: 0 the DROP heights (10–40 mm), 1 a 0.1 m drop. A gate is a bound on
every trial (or on a count: losses, and trials that raised, which no stage
allows); the machine's and the host's own (SAFETY) hold on lost trials too,
the catch's only on the caught. `gates.json` keeps every trial.

    uv run python -m catching.gates [--stage 0 1] [-n 200] [--seed 0] [-j N] [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.montecarlo import LEVEL
from balance.scenarios import DROP
from balance.sensor import CameraSpec
from space.cores import count, workers

from host.catch import CatchSpec

from .trial import run

PLAN_MS = 1e3 * CatchSpec().plan_delay  # the trials take every plan to be in force this long after its frame
SAFETY = {"plan_acc_max", "tick_us_p99", "plan_ms_max", "over23_ms", "jumps"}  # judged on every trial that ran
STAGES = {0: {"height": DROP["height"]}, 1: {"height": (100.0, 100.0)}}
# (metric, bound, what): every trial within the bound; "lost" bounds the count
GATES = {
    0: [("errors", 0, "例外"), ("jumps", 0, "不連續計畫"), ("lost", 0, "掉落"), ("hop", 3.0, "hop mm"),
        ("land_v_rel", 120.0, "落定閉合 mm/s"),
        ("plan_acc_max", 1.01 * 30000.0, "平台加速度 mm/s²"), ("handoff", 0.3, "交接 s"),
        ("tick_us_p99", 200.0, "Catch tick p99 µs"), ("plan_ms_max", PLAN_MS, "規劃 wall ms"),
        ("over23_ms", 100.0, "追隨誤差 > 23° ms")],
    1: [("errors", 0, "例外"), ("jumps", 0, "不連續計畫"), ("lost", 1, "掉落"), ("hop", 3.0, "hop mm"),
        ("touches", 2, "touch"), ("settle", 0.5, "settle s"),
        ("plan_ms_max", PLAN_MS, "規劃 wall ms"), ("over23_ms", 100.0, "追隨誤差 > 23° ms")],
}


def draw(rng: np.random.Generator, stage: int) -> dict:
    a = rng.uniform(0, 2 * math.pi)
    xy = DROP["r"] * math.sqrt(rng.uniform()) * np.array([math.cos(a), math.sin(a)])
    noise = float(rng.uniform(0.2, 1.0))
    return {"stage": stage, "ball": ("golf", "pingpong")[rng.integers(2)],
            "xy": xy.round(2).tolist(), "height": float(rng.uniform(*STAGES[stage]["height"])),
            "v": [*(rng.uniform(-1, 1, 2) * DROP["v"] / math.sqrt(2)).round(1).tolist(), 0.0],
            "de": float(rng.uniform(-0.05, 0.05)), "mu": float(rng.uniform(0.5, 1.5)),
            "cd": float(rng.uniform(0.8, 1.2)), "latency": float(rng.uniform(0.010, 0.040)),
            "noise_px": noise, "level": rng.uniform(-LEVEL, LEVEL, 2).round(3).tolist()}


def trial(job) -> dict:
    i, c = job
    b = BALLS[c["ball"]]
    truth = replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"])
    cam = CameraSpec(latency=c["latency"], noise_px=c["noise_px"], noise_d_px=c["noise_px"])
    try:
        m, _ = run({"xy": c["xy"], "height": c["height"], "v": c["v"]}, c["ball"], truth, cam, seed=i,
                   level=tuple(c["level"]))
    except (ValueError, RuntimeError) as e:  # a failed trial is a failed gate, not a dead run
        m = {"lost": True, "error": f"{type(e).__name__}: {e}"}
    return {"i": i, **c, **m}


def judge(stage: int, trials: list[dict]) -> list[dict]:
    out = []
    for key, bound, what in GATES[stage]:
        if key in ("lost", "errors"):
            n = sum(bool(t["lost"] if key == "lost" else "error" in t) for t in trials)
            out.append({"gate": what, "key": key, "bound": bound, "value": n, "pass": n <= bound})
            continue
        vals = [t.get(key) for t in trials if "error" not in t and (key in SAFETY or not t["lost"])]
        missing = sum(v is None for v in vals)  # never settled, never handed off
        worst = max((v for v in vals if v is not None), default=None)
        p95 = float(np.percentile([v for v in vals if v is not None], 95)) if vals and missing < len(vals) else None
        fails = missing + sum(v is not None and v > bound for v in vals)
        out.append({"gate": what, "key": key, "bound": bound, "value": worst, "p95": p95, "fails": fails,
                    "pass": fails == 0})
    return out


def show(g: dict) -> str:
    if g["key"] in ("lost", "errors"):
        return f"{g['key']} {g['value']}  {'PASS' if g['pass'] else 'FAIL'}"
    worst = "—" if g["value"] is None else f"{g['value']:.3f}"
    p95 = "—" if g["p95"] is None else f"{g['p95']:.3f}"
    return f"worst {worst}  p95 {p95}  {'PASS' if g['pass'] else 'FAIL'} ({g['fails']} fail)"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--stage", type=int, nargs="+", default=[0, 1], choices=sorted(STAGES))
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes (default: space/cores.py)")
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/catching"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    res = {}
    with ProcessPoolExecutor(a.j or workers()) as ex:
        for stage in a.stage:
            rng = np.random.default_rng([a.seed, stage])
            trials = list(ex.map(trial, [(i, draw(rng, stage)) for i in range(a.n)]))
            res[str(stage)] = {"n": a.n, "gates": judge(stage, trials), "trials": trials}
            for g in res[str(stage)]["gates"]:
                print(f"stage {stage} {g['gate']:16} ≤ {g['bound']:<8g} {show(g)}", flush=True)
    (a.out / "gates.json").write_text(json.dumps({"seed": a.seed, "stages": res}, indent=1))
    print(f"-> {a.out / 'gates.json'}")


if __name__ == "__main__":
    main()
