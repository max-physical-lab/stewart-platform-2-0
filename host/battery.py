"""The stability battery: the machine's margin against each kind of
disturbance (host/disturb.py) in Balance, Stream-hold and Move, and its
frequency response from chirps (host/frf.py), on the live session's own
code (host/trial.py: the same host, firmware, drives and plant).

    uv run python -m host.battery [--quick] [--modes balance,stream,move] [--only tap|…] [-j N] [--shard i/k] [-o DIR]
    sh tools/lane.sh 8 npm run battery            # the same, on the cloud box

Each LADDER raises one field of a disturbance geometrically (×STEP from its
start) until a trial fails (host/response.py `survived`: no fault, the ball
kept, the pose in the motion space, settled within its timeout) or the
field's limit, then bisects BISECT times between the last pass and the first
fail: the margin is the last pass, with why the first fail failed. Ladders
run in parallel (space/cores.py workers), each in order in its worker.
--quick: one mode (stream), three rungs a ladder, no bisection, one chirp.
Writes DIR/report.json (every trial's metrics), report.md (a table per
kind, the frequency response), bode.png.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from space import shard
from space.cores import count, workers

from . import frf, trial as T
from .kinds import Refused
from .response import TIMEOUT_S

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "stability"
STEP, BISECT, SEED = 2.0, 2, 1
# name: (the disturb fields, the field raised, its first value, its limit, its unit)
LADDERS = {
    "tap, edge, down": ({"kind": "tap", "at": [110, 0], "dir": [0, 0, -1]}, "size", 0.1, 20.0, "N·s"),
    "tap, side": ({"kind": "tap", "at": [0, 0], "dir": [1, 0, 0]}, "size", 0.1, 20.0, "N·s"),
    "push, side (1 s)": ({"kind": "push", "at": [0, 0], "dir": [1, 0, 0], "hold": 1.0}, "size", 5.0, 300.0, "N"),
    "step load, 110 mm (2 s)": ({"kind": "step", "at": [110, 0], "hold": 2.0}, "size", 5.0, 300.0, "N"),
    "weight, 60 mm": ({"kind": "weight", "at": [60, 0]}, "mass", 0.1, 10.0, "kg"),
    "weight, 110 mm": ({"kind": "weight", "at": [110, 0]}, "mass", 0.1, 10.0, "kg"),
    "twist, yaw tap": ({"kind": "twist"}, "size", 0.02, 2.0, "N·m·s"),
    "wind, side (6 s)": ({"kind": "wind", "T": 6.0}, "size", 1.0, 60.0, "N rms, mean 2×"),
    "table shake, 3 Hz x (3 s)": ({"kind": "shake", "T": 3.0}, "size", 1.0, 50.0, "m/s²"),
}
CHIRP_T = 10.0  # s: at CHIRP_F[1] the profile steps 2 plant ticks a row (≥ 40 rows a cycle) and host/profiles.py caps a row count at 60000 (≤ 12 s)
CHIRP_F = (0.5, 100.0)  # Hz: past the plate's modes (41, 50, 55 Hz: docs/impulse-singularity.md); 0.5–30 made a 23 Hz "resonance" of its last band
_refs: dict = {}


def _horizon(dist: dict) -> float:
    """s a trial of it can last: the disturbance, the weight's hold, the response's timeout."""
    return float(dist.get("T", 0)) + float(dist.get("hold", 0)) + 2 * float(dist.get("rise", 0.15)) + T.WEIGHT_HOLD + TIMEOUT_S + 0.5


def _init(refs: dict) -> None:
    _refs.update(refs)


def _reference(key) -> tuple:
    mode, horizon = key
    return key, T.reference(mode, SEED, horizon)


def climb(run, x: float, top: float, rungs: int, bisect: int) -> tuple:
    """The ladder: run(v) -> survived (None: refused, the ladder ends there) from x, ×STEP up to top for
    `rungs` rungs, then `bisect` bisections between the last pass and the first fail -> (last pass, first fail)."""
    ok = bad = None
    for _ in range(rungs):
        got = run(x)
        if got is None:
            break
        if got:
            ok = x
        else:
            bad = x
            break
        if x >= top:
            break
        x = min(top, x * STEP)
    if ok is not None and bad is not None:
        ok, bad = geo_bisect(run, ok, bad, bisect)
    return ok, bad


def geo_bisect(run, ok: float, bad: float, n: int, snap=lambda v: v) -> tuple:
    """`n` geometric bisections between a pass `ok` and a fail `bad`: run(mid) -> survived (None: refused, the
    bisection ends there); each mid is `snap`ped first -> (last pass, first fail)."""
    for _ in range(n):
        mid = snap(float(np.sqrt(ok * bad)))
        got = run(mid)
        if got is None:
            break
        if got:
            ok = mid
        else:
            bad = mid
    return ok, bad


def ladder(job) -> dict:
    """One ladder in one mode: every rung's metrics, the margin, the first failure."""
    name, mode, rungs, bisect = job
    base, field, x, top, unit = LADDERS[name]
    ref = _refs[(mode, HORIZON)]
    runs = []

    def run(v):  # -> survived; None: refused (past a limit, no room: the ladder ends there; a bad command raises)
        try:
            r = T.trial(mode, {**base, field: round(float(v), 6)}, SEED, ref)
        except Refused as e:
            runs.append({field: v, "refused": str(e)})
            return None
        runs.append({field: v, **r["metrics"], "sag": r["sag"]})
        return r["metrics"]["survived"] is True
    ok, bad = climb(run, x, top, rungs, bisect)
    fail = next((r for r in runs if r[field] == bad), None)
    return {"name": name, "mode": mode, "field": field, "unit": unit, "margin": ok, "fails": bad,
            "why": None if fail is None else _why(fail), "runs": runs}


def _why(m: dict) -> str:
    return ("trip: " + m["fault"] if m["fault"] else "the ball fell" if m["ball"] == "fell"
            else "left the motion space" if m["inSpace"] is False
            else "did not settle" if not m["done"] or m["settle"] is None else "?")


def chirp(job) -> dict:
    name, dist, u, y, units = job
    r = T.trial("stream", {**dist, "f0": CHIRP_F[0], "f1": CHIRP_F[1], "T": CHIRP_T}, SEED, _refs[("stream", CHIRP_T + TIMEOUT_S + 1)],
                trace=True)
    return {"name": name, "units": units, **frf.response(r["trace"], u, y, *CHIRP_F)}


HORIZON = max(_horizon(b) for b, *_ in LADDERS.values())


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--modes", default=",".join(T.MODES))
    ap.add_argument("--only", default=None, help="ladder names containing any of these, |-separated")
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    shard.add(ap)
    a = ap.parse_args()
    modes = ["stream"] if a.quick else a.modes.split(",")
    names = [n for n in LADDERS if a.only is None or any(s in n for s in a.only.split("|"))]
    chirps = frf.CHIRPS[:1] if a.quick else frf.CHIRPS
    if a.shard and a.shard[0]:  # the chirps' frequency responses are shard 0's
        chirps = []
    w0, n = time.perf_counter(), a.j or workers()
    jobs = shard.take([(nm, m, 3 if a.quick else 10, 0 if a.quick else BISECT) for m in modes for nm in names], a.shard)
    keys = [(m, HORIZON) for m in dict.fromkeys(j[1] for j in jobs)] + ([("stream", CHIRP_T + TIMEOUT_S + 1)] if chirps else [])
    with ProcessPoolExecutor(n) as ex:
        refs = dict(ex.map(_reference, keys))
    print(f"references: {len(refs)} in {time.perf_counter() - w0:.0f} s", flush=True)
    with ProcessPoolExecutor(n, initializer=_init, initargs=(refs,)) as ex:
        fl = [ex.submit(chirp, c) for c in chirps]
        out = []
        for r in ex.map(ladder, jobs):
            out.append(r)
            print(f"{r['mode']:8} {r['name']:28} margin {r['margin']} ({r['field']}), fails {r['fails']}: {r['why']}",
                  flush=True)
        frs = [f.result() for f in fl]
    a.out.mkdir(parents=True, exist_ok=True)
    report = {"seed": SEED, "modes": modes, "ladders": out, "frf": frs, "wall_s": time.perf_counter() - w0}
    if a.shard:  # the merge (tools/shardmerge.py) writes the report and the Bode plot
        (a.out / shard.name("report", a.shard)).write_text(json.dumps({**report, "shard": list(a.shard)}, indent=1))
        print(f"shard {a.shard[0]}/{a.shard[1]}: {len(out)} ladders -> {a.out} ({report['wall_s']:.0f} s)")
        return
    (a.out / "report.json").write_text(json.dumps(report, indent=1))
    from .battery_report import markdown  # noqa: PLC0415
    (a.out / "report.md").write_text(markdown(report))
    if frs:
        frf.plot(frs, a.out / "bode.png")
    print(f"-> {a.out} ({report['wall_s']:.0f} s)")


if __name__ == "__main__":
    main()
