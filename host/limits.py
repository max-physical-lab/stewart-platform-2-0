"""Balance's limits: how hard the balancer can be pushed, per direction, on machine samples.

The stability battery's ladders (host/battery.py `climb`) in Balance with the ball on the plate, plus
the cases the ball itself brings. Each LADDER raises one field geometrically until a trial fails, then
bisects: the limit is the last pass. Every ladder runs per direction (+x +y −x −y, plate frame) and per
seed (a session's own draw of the machine: drive clocks, USB, G474 phase, camera phase); the report gives
the worst and the median over seeds. A trial passes (ball cases) when the ball is at rest within SETTLE_MM
of the target on the plate (balance/scenarios.py's convergence; a load that stays: over its last second) and
nothing tripped; (plate cases) when host/response.py `survived`.

  ball kick     speed (mm/s) of a kick at the ball, then free                        the largest recovered
  ball offset   rest radius (mm) the ball is let go at                               the largest recovered
  ball wind     constant rolling acceleration (m/s², 4 s) on the ball                 the largest held
  level error   hidden mis-level of the machine's zero (deg, along the direction)    the largest kept in the band
  plate tap, push, step load, weight, table shake at f Hz (host/disturb.py)          as in the battery
plus, per seed: the steady error (undisturbed, 5 s), the settling time of a 60 mm offset, and the
sensitivity S(f) to a 1 m/s² table shake (the ball's error amplitude over the free ball's a/ω²: 1 = control
does nothing), whose crossing of 1 is the rejection bandwidth.

    uv run python -m host.limits [--ctl k=v,…] [--kf k=v,…] [--seeds 3] [--ball golf|pingpong] [--only kick|offset] [--quick] [-j N] [--shard i/k] [-o DIR]
    sh tools/lane.sh 6 uv run python -m host.limits --ctl guard=0 -o design/out/limits/noguard   # the cloud box
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from balance.ball import BALLS
from balance.control import overrides
from balance.scenarios import LANDED_MM, SETTLE_MM
from space import shard
from space.cores import count, workers

from . import battery as B, trial as T, world
from .host import BELIEFS
from .live import Live

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "design" / "out" / "limits"
DIRS = {"+x": 0.0, "+y": 90.0, "-x": 180.0, "-y": 270.0}  # deg in the plate frame
DT, HOLD, TIMEOUT, WIND_S, REST_S, SHAKE_S = 0.005, 0.5, 8.0, 4.0, 5.0, 6.0
# name: (case, the field raised, first value, limit, unit)
BALL = {
    "ball kick": ("kick", "speed", 100.0, 1600.0, "mm/s"),
    "ball offset": ("offset", "r", 30.0, 135.0, "mm"),
    "ball wind (4 s)": ("wind", "accel", 0.2, 3.0, "m/s² rolling"),
    "level error": ("level", "deg", 0.5, 8.0, "deg"),
}
PLATE = {  # name: (disturb fields, field raised, first, limit, unit, along the direction?)
    "plate tap, side": ({"kind": "tap", "at": [0, 0]}, "size", 0.1, 20.0, "N·s", True),
    "plate push, side (1 s)": ({"kind": "push", "at": [0, 0], "hold": 1.0}, "size", 5.0, 300.0, "N", True),
    "plate step load, 110 mm (2 s)": ({"kind": "step", "at": [110, 0], "hold": 2.0}, "size", 5.0, 300.0, "N", False),
    "weight, 60 mm": ({"kind": "weight", "at": [60, 0]}, "mass", 0.1, 10.0, "kg", False),
    "weight, 110 mm": ({"kind": "weight", "at": [110, 0]}, "mass", 0.1, 10.0, "kg", False),
    **{f"table shake {f:g} Hz (3 s)": ({"kind": "shake", "T": 3.0, "f": f}, "size", 0.5, 60.0, "m/s²", True)
       for f in (0.5, 1, 2, 4, 8)},
}
S_FREQS = (0.5, 1.0, 2.0, 4.0, 8.0)
_state: dict = {}


def _init(refs: dict, ctl: str = "", kf: str = "", ball: str = "golf", belief: str = "lagged") -> None:
    from . import live  # noqa: PLC0415
    live.SPEC = replace(live.SPEC, **overrides(ctl))  # the sessions below build their balancer from it
    live.Live.kf = replace(live.KF, **overrides(kf))
    live.Live.belief = belief
    _state["refs"], _state["ball"] = refs, ball


def _unit(deg: float) -> np.ndarray:
    return np.array([np.cos(np.radians(deg)), np.sin(np.radians(deg))])


def session(seed: int, level=(0.0, 0.0)) -> Any:  # a Live; pyright cannot follow its attributes
    """Balance at home with the ball placed at the center, run to T.T_D."""
    s: Any = Live(T._rig(), lambda m: None, ball=_state["ball"], powered=True, seed=seed)
    if any(level):
        s.runner.machine.level(*level)
    s._apply({"type": "mode", "mode": "balance"})
    T._run(s, 1.2)
    s._apply({"type": "sim", "action": "place"})
    T._run(s, T.T_D - s.plant.t)
    return s


def ball_trial(case: str, v: float, angle: float, seed: int, shake: float | None = None) -> dict:
    """One ball case; `v` its size (BALL's field), `angle` the direction (deg, plate frame). -> metrics."""
    u = _unit(angle)
    s = session(seed, tuple(v * u) if case == "level" else (0.0, 0.0))
    p, t0 = s.plant, s.plant.t
    target = np.array(s.spec.target)
    end = {"kick": TIMEOUT, "offset": TIMEOUT, "wind": WIND_S, "level": REST_S, "shake": SHAKE_S}[case]
    if case == "kick":
        p.kick(v * u)
    elif case == "offset":
        p.place_ball(tuple(v * u))
    elif case == "wind":
        p.push[:] = p.ball.mass * (1 + p.ball.k) * v * np.array([*u, 0.0])
        s.runner.at(t0 + WIND_S, lambda q: q.push.__setitem__(slice(None), 0.0))
    elif case == "shake":
        from . import disturb  # noqa: PLC0415
        disturb.of(s, space=False).start({"type": "sim", "action": "disturb", "kind": "shake", "T": SHAKE_S, "f": shake,
                                          "size": v, "dir": [*u, 0.0]}, s.rng, None)
    ts, err, gap, tilt, fault, fell = [], [], [], 0.0, None, False
    while p.t < t0 + end:
        T._run(s, DT)
        b = p.ball_state()
        ts.append(p.t - t0)
        err.append(float(np.hypot(*(b["pos"][:2] - target))))
        gap.append(float(b["pos"][2]))
        tilt = max(tilt, float(np.abs(p.pose()[3:5]).max()))
        fault = fault or s.runner.machine.status().fault
        if world.fell(p) or np.hypot(*b["pos"][:2]) > 160:
            fell = True
            break
    s.stop()
    ts, err, gap = np.array(ts), np.array(err), np.array(gap)
    inside = (err < SETTLE_MM) & (gap < LANDED_MM)
    k = ts >= ts[-1] - 1.0  # the last second
    after = np.where(~inside)[0]  # settled: inside from the sample after the last one outside
    settle = None if fell or (len(after) and after[-1] + 1 >= len(ts)) else (float(ts[after[-1] + 1]) if len(after) else 0.0)
    if case in ("kick", "offset"):
        ok = settle is not None and ts[-1] - settle >= HOLD
    else:  # a load that stays: at rest in the band over its last second
        ok = bool(inside[k].all())
    return {"survived": bool(ok and not fell and not fault), "settle": settle, "max_mm": float(err.max()),
            "steady_rms_mm": float(np.sqrt(np.mean(err[k] ** 2))), "tilt_deg": tilt, "fault": fault, "fell": fell, "v": v}


def sensitivity(freq: float, seed: int, size: float = 1.0) -> float:
    """S(f): the ball's error amplitude over the free ball's a/ω² for a table shake of `size` m/s² at freq."""
    r = ball_trial("shake", size, 0.0, seed, shake=freq)
    return r["steady_rms_mm"] * np.sqrt(2) / (size * 1e3 / (2 * np.pi * freq) ** 2)


def ladder_job(job) -> dict:
    name, direction, seed, rungs, bisect = job
    if name in BALL:
        case, field, x, top, unit = BALL[name]
        a = DIRS[direction]
        runs = []

        def run_ball(v):
            r = ball_trial(case, round(float(v), 4), a, seed)
            runs.append(r)
            return r["survived"]
    else:
        base, field, x, top, unit, along = PLATE[name]
        ref = _state["refs"][seed]
        runs = []

        def run_plate(v):
            d = {**base, field: round(float(v), 6)}
            if along:
                d["dir"] = [*_unit(DIRS[direction]), 0.0]
            try:
                r = T.trial("balance", d, seed, ref, ball_name=_state["ball"])
            except Exception as e:  # noqa: BLE001 — a refused rung ends the ladder
                runs.append({field: v, "refused": str(e)})
                return None
            runs.append({field: v, **r["metrics"]})
            return r["metrics"]["survived"] is True
    ok, bad = B.climb(run_ball if name in BALL else run_plate, x, top, rungs, bisect)
    return {"name": name, "dir": direction, "seed": seed, "unit": unit, "margin": ok, "fails": bad, "runs": runs}


def rest_job(job) -> dict:
    """Per seed: the steady error of an undisturbed ball, the settling of a 60 mm offset, S(f)."""
    seed = job
    rest = ball_trial("level", 0.0, 0.0, seed)
    off = [ball_trial("offset", 60.0, a, seed) for a in (0.0, 90.0)]
    return {"seed": seed, "steady_rms_mm": rest["steady_rms_mm"], "offset_settle": [o["settle"] for o in off],
            "S": {f: sensitivity(f, seed) for f in S_FREQS}}


def _reference(seed: int):
    return seed, T.reference("balance", seed, B.HORIZON, _state["ball"])


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ctl", default="", help="ControlSpec fields, e.g. a=3000,slew=250 (balance/control.py)")
    ap.add_argument("--kf", default="", help="KFSpec fields, e.g. accel=2000 (balance/estimator.py)")
    ap.add_argument("--belief", default="lagged", choices=BELIEFS, help="the host's plate-pose belief (host/host.py)")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--ball", default="golf", choices=list(BALLS), help="the ball on the plate")
    ap.add_argument("--only", default=None, help="ladder names containing any of these, |-separated")
    ap.add_argument("--quick", action="store_true", help="+x only, one seed, 4 rungs, no bisection")
    ap.add_argument("--dirs", default=None, help="directions, ,-separated (default: all four)")
    ap.add_argument("--bisect", type=int, default=2)
    ap.add_argument("--norest", action="store_true", help="skip the steady/settling/sensitivity runs")
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    shard.add(ap)
    a = ap.parse_args()
    seeds = [1] if a.quick else list(range(1, a.seeds + 1))
    names = [n for n in (*BALL, *PLATE) if a.only is None or any(s in n for s in a.only.split("|"))]
    dirs = a.dirs.split(",") if a.dirs else ["+x"] if a.quick else list(DIRS)
    w0, n = time.perf_counter(), a.j or workers()
    jobs = []
    for nm in names:
        for d in dirs if nm in BALL or PLATE.get(nm, (0,) * 6)[5] else dirs[:1]:
            jobs += [(nm, d, s, 4 if a.quick else 10, 0 if a.quick else a.bisect) for s in seeds]
    jobs = shard.take(jobs, a.shard)  # a shard: its jobs, the references and the rest runs it needs
    need = sorted({j[2] for j in jobs if j[0] in PLATE})
    with ProcessPoolExecutor(n, initializer=_init, initargs=({}, a.ctl, a.kf, a.ball, a.belief)) as ex:
        refs = dict(ex.map(_reference, need))
    with ProcessPoolExecutor(n, initializer=_init, initargs=(refs, a.ctl, a.kf, a.ball, a.belief)) as ex:
        rest = [ex.submit(rest_job, s) for s in shard.take(seeds, a.shard)] if a.only is None and not a.norest else []
        out = []
        for r in ex.map(ladder_job, jobs):
            out.append(r)
            print(f"{r['name']:30} {r['dir']:3} seed {r['seed']}: {r['margin']} {r['unit']} (fails {r['fails']})", flush=True)
        rests = [f.result() for f in rest]
    a.out.mkdir(parents=True, exist_ok=True)
    rep = {"ctl": a.ctl, "kf": a.kf, "ball": a.ball, "seeds": seeds, "ladders": out, "rest": rests, "wall_s": time.perf_counter() - w0}
    if a.shard:  # the merge (tools/shardmerge.py) writes the report
        (a.out / shard.name("limits", a.shard)).write_text(json.dumps({**rep, "shard": list(a.shard)}, indent=1))
        print(f"shard {a.shard[0]}/{a.shard[1]}: {len(out)} ladders -> {a.out} ({rep['wall_s']:.0f} s)")
        return
    (a.out / "limits.json").write_text(json.dumps(rep, indent=1))
    from .limits_report import markdown  # noqa: PLC0415
    (a.out / "limits.md").write_text(markdown(rep))
    print(f"-> {a.out} ({rep['wall_s']:.0f} s)")


if __name__ == "__main__":
    main()
