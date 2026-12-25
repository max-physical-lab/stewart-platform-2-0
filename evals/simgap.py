"""Does the simulator's spread of machines and balls cover the real one? A ruler for what a law, or a policy learned in simulation, will meet on REAL.

The simulator is not fitted to a recording here. A ball test is run on many simulated machines, each drawn by evals/machines.py, and the same
numbers (`signature`) are read off those runs and off REAL's recordings of the same test, from what both have: the camera's sightings and the tilt asked.
Where REAL's runs lie among the simulated ones says which it is:

  covered    REAL is inside the spread: nothing to do, however far its value is from the middle
  outside    REAL is beyond nearly all simulated runs: the draw lacks something. Widen its range, or add the disturbance that is missing, by its size
  too wide   REAL's runs fill a small part of the spread: the policy is made careful for machines there are none of

and, of all numbers at once, whether a REAL run could be one of the simulated (`together`).

    uv run python -m evals.simgap sim G1 H1 --truth pingpong --draws 0-31 [--wide|--learned] [-j N] > rows.jsonl
    uv run python -m evals.simgap real pingpong=20.0 TAPE… > real.jsonl          (the ball's name and radius, mm)
    uv run python -m evals.simgap cover rows.jsonl… real.jsonl [-o table.json]

`sim` keeps the test's orders (its seed) and changes the machine, the camera and the ball with each draw, so what differs between two rows is the machine.
The numbers of a run:

  gain        the ball's acceleration over g·sin(tilt): 0.71 a solid ball, 0.60 a shell
  delay_ms    from the tilt asked to the ball's acceleration
  drag        mm/s² against the way it rolls
  lean_deg    the constant pull, as a tilt (the level error)
  left        mm/s² rms of its acceleration that these four do not explain: the force the model has no name for
  left_long   how alike that force is 0.1 s later (0: a noise, 1: a slope)
  left_5, left_20, left_60   how alike it is 5, 20 and 60 mm of its way on: what lies on the ball comes with the way and not with the time
  jitter_mm   rms of the sightings above 6 Hz
  off_mm, far_mm   the ball from where it was to be: rms, largest
  sway_1_3, sway_3_6, sway_6_15, sway_15_40   deg/s rms of the asked tilt's rate in those Hz"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from bench import ballrun, inputs
from control.balltests import TESTS, Program
from core import procpool
from core.units import G_MM
from evals import balltests, machines

STEP = 0.01  # s, a sample of the fit
HALF = 9  # samples each side: a parabola through 0.19 s of the ball's way gives its speed and acceleration there
LAGS = range(0, 16)  # samples the acceleration may be behind the tilt asked
ROLLS = (
    10.0  # mm/s: slower than this a ball has little of a way to be dragged against (its sightings scatter by up to 4)
)
RIM_MM = 105.0  # farther out the rail may push it
SWAYS = ((1, 3), (3, 6), (6, 15), (15, 40))  # Hz
RATE = 200.0  # Hz, the tilt is read at
OUTSIDE = 0.05  # a REAL run below this share of the simulated ones, or above 1 less it, is outside
WAYS = (5, 20, 60)  # mm
NEAR = 3  # a run is held against so many simulated ones nearest to it
NAMES = (
    "gain",
    "delay_ms",
    "drag",
    "lean_deg",
    "left",
    "left_long",
    *(f"left_{w}" for w in WAYS),
    "jitter_mm",
    "off_mm",
    "far_mm",
)
KEYS = (*NAMES, *(f"sway_{a}_{b}" for a, b in SWAYS))

Draw = Callable[[str, int], machines.Drawn]


class Trace(NamedTuple):
    """A run's program as both machines record it: the ball where the camera saw it and where it was to be (mm), the tilt asked (roll, pitch, deg)."""

    t: np.ndarray  # s, each sighting's exposure
    xy: np.ndarray
    goal: np.ndarray
    tick: np.ndarray  # s
    tilt: np.ndarray


def _spectrum(x: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """(Hz, the share of the mean square of `x` (n, 2) at each), under a Hann window: a run ends elsewhere than it began, and that jump is no motion."""
    w = np.hanning(len(x))[:, None]
    x = (x - x.mean(0)) * w / np.sqrt(np.mean(w**2))
    p = (np.abs(np.fft.rfft(x, axis=0)) ** 2).sum(1) / len(x) ** 2
    p[1 : (len(x) + 1) // 2] *= 2
    return np.fft.rfftfreq(len(x), step), p


def _alike(now: np.ndarray, then: np.ndarray) -> float:
    """The correlation of two rows of forces (n, 2), of those known at both; 0 with too few to say."""
    ok = np.isfinite(now).all(axis=1) & np.isfinite(then).all(axis=1)
    a, b = now[ok].ravel(), then[ok].ravel()
    return float(np.corrcoef(a, b)[0, 1]) if ok.sum() >= 50 else 0.0


def _rolls(tr: Trace) -> dict[str, float]:
    """The ball's equation of motion fitted to the run: gain, delay, drag, lean, and what they leave."""
    u = np.arange(-HALF, HALF + 1) * STEP
    fit = np.linalg.pinv(np.column_stack([np.ones_like(u), u, u * u / 2]))
    # the parabola's acceleration is a weighted mean of the true one: the tilt and the drag, which turns with the way, are weighed alike
    weigh = np.array([fit[2] @ np.maximum(u - s, 0) for s in u])
    weigh /= weigh.sum()

    def slid(y: np.ndarray, w: np.ndarray) -> np.ndarray:
        return np.column_stack([np.convolve(c, w[::-1], "valid") for c in y.T])

    t = np.arange(tr.t[0], tr.t[-1], STEP)
    x = np.column_stack([np.interp(t, tr.t, c) for c in tr.xy.T])
    pos, v, a = (slid(x, w) for w in fit)
    speed = np.hypot(*v.T)
    keep = np.hypot(*pos.T) < RIM_MM
    each = np.gradient(x, STEP, axis=0)
    against = slid(-each / np.maximum(np.hypot(*each.T), ROLLS)[:, None], weigh)
    one, none = np.ones(keep.sum()), np.zeros(keep.sum())
    y = np.concatenate([a[keep, 0], a[keep, 1]])
    best: tuple[float, int, np.ndarray, np.ndarray] | None = None
    for lag in LAGS:
        roll, pitch = (np.radians(np.interp(t - lag * STEP, tr.tick, c)) for c in tr.tilt.T)
        pull = slid(G_MM * np.column_stack([np.sin(pitch), -np.sin(roll) * np.cos(pitch)]), weigh)[keep]
        m = np.column_stack(
            [pull.T.ravel(), against[keep].T.ravel(), np.concatenate([one, none]), np.concatenate([none, one])]
        )
        c = np.linalg.lstsq(m, y, rcond=None)[0]
        left = y - m @ c
        if best is None or left @ left < best[0]:
            best = float(left @ left), lag, c, left
    assert best is not None
    _, lag, c, left = best
    both = np.full((len(t) - 2 * HALF, 2), np.nan)
    both[keep] = left.reshape(2, -1).T
    n = round(0.1 / STEP)
    rolling = np.flatnonzero(speed > ROLLS)
    way = np.cumsum(speed[rolling]) * STEP
    ways: dict[str, float] = {}
    for w in WAYS:
        on = np.searchsorted(way, way + w)
        there = on < len(way)
        ways[f"left_{w}"] = _alike(both[rolling[there]], both[rolling[on[there]]])
    return {
        "gain": float(c[0]),
        "delay_ms": 1e3 * lag * STEP,
        "drag": float(c[1]),
        "lean_deg": float(np.degrees(np.hypot(c[2], c[3]) / (max(c[0], 0.1) * G_MM))),
        "left": float(np.sqrt(2 * np.mean(left**2))),
        "left_long": _alike(both[:-n], both[n:]),
        **ways,
    }


def signature(tr: Trace) -> dict[str, float]:
    """The run's numbers (the module's text). ValueError: too little of it was seen to say."""
    if len(tr.t) < 200 or tr.t[-1] - tr.t[0] < 5.0:
        raise ValueError(f"{len(tr.t)} sightings: too few")
    grid = np.arange(tr.t[0], tr.t[-1], STEP)
    f, p = _spectrum(np.column_stack([np.interp(grid, tr.t, c) for c in tr.xy.T]), STEP)
    ticks = np.arange(tr.tick[0], tr.tick[-1], 1 / RATE)
    rate = np.gradient(np.column_stack([np.interp(ticks, tr.tick, c) for c in tr.tilt.T]), 1 / RATE, axis=0)
    fr, pr = _spectrum(rate, 1 / RATE)
    off = np.hypot(*(tr.xy - tr.goal).T)
    return {
        **_rolls(tr),
        "jitter_mm": float(np.sqrt(p[f > 6].sum())),
        "off_mm": float(np.sqrt(np.mean(off**2))),
        "far_mm": float(off.max()),
        **{f"sway_{a}_{b}": float(np.sqrt(pr[(fr >= a) & (fr < b)].sum())) for a, b in SWAYS},
    }


def _cut(t: np.ndarray, t0: float, secs: float) -> np.ndarray:
    return (t >= t0) & (t <= t0 + secs)


def simulated(log: dict[str, Any], p: Program) -> Trace:
    """The program's part of a simulated run (evals/scenarios.py run). ValueError: it never began."""
    if (t0 := log["began"]) is None:
        raise ValueError("the ball did not come to rest at the start")
    seen = np.array([(f.t - log["t0"], *f.xy) for f in log["frames"] if f.xy is not None], float).reshape(-1, 3)
    seen = seen[_cut(seen[:, 0], t0, p.secs)]
    on = _cut(log["t"], t0, p.secs)
    goal = ballrun.goals_of({"program": p.to_dict(), "t0": t0}, seen[:, 0], log["told"])
    return Trace(seen[:, 0], seen[:, 1:], goal, log["t"][on], log["cmd"][on, 3:5])


def recorded(name: str, radius_mm: float) -> tuple[str, Trace]:
    """(the test, the program's part) of a recording on a hub. ValueError: it holds no ball test that began."""
    file, rig, cam = inputs.of(name)
    b = ballrun.read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), radius_mm)
    kept = b.document.header["meta"].get("test")
    if kept is None or kept["t0"] is None:
        raise ValueError("no ball test that began")
    p = Program.from_dict(kept["program"])
    ok = np.isfinite(b.xy[:, 0]) & _cut(b.t, kept["t0"], p.secs)
    tick = np.asarray(b.run.tick_t, float)
    on = _cut(tick, kept["t0"], p.secs)
    goal = ballrun.goals_of(kept, b.t[ok], b.marks)
    return p.test, Trace(b.t[ok], b.xy[ok], goal, tick[on], b.run.setpoint[on, 3:5])


def _one(machine: balltests.Machine, draw_of: Draw, job: tuple[str, int]) -> dict[str, Any]:
    test, draw = job
    m = draw_of(machine.truth, draw)
    p, log, _ = machine.play(test, draw, orders=0, drawn=m)
    row: dict[str, Any] = {"from": "sim", "test": test, "ball": machine.truth, "draw": draw, "drawn": m.numbers}
    row["ok"] = balltests.verdict(p, log)["ok"]
    try:
        return {**row, "numbers": signature(simulated(log, p))}
    except ValueError as e:
        return {**row, "numbers": None, "why": str(e)}


def _real(ball: str, radius_mm: float, name: str) -> dict[str, Any]:
    row: dict[str, Any] = {"from": "real", "ball": ball, "run": Path(name).name}
    try:
        test, tr = recorded(name, radius_mm)
        return {**row, "test": test, "numbers": signature(tr)}
    except ValueError as e:
        return {**row, "test": None, "numbers": None, "why": str(e)}


def cover(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per number, over every REAL run that has simulated runs of its test and ball: `share` of REAL's runs inside the simulated 5 to 95 %, `rank` its runs'
    median place among them (0 to 1; 0.5: the middle), `shift` the median distance from the simulated median in simulated spreads (robust sd), `width` the
    spread of REAL's places over that of a draw as wide as REAL (1: alike, near 0: the draw is far too wide), and `word`."""
    sims: dict[tuple[str, str], list[dict[str, float]]] = {}
    reals: list[tuple[tuple[str, str], dict[str, float]]] = []
    for r in rows:
        if r["numbers"] is not None:
            key = (r["ball"], r["test"])
            if r["from"] == "sim":
                sims.setdefault(key, []).append(r["numbers"])
            else:
                reals.append((key, r["numbers"]))
    out: dict[str, dict[str, Any]] = {}
    for name in KEYS:
        places, shifts = [], []
        for key, got in reals:
            if key in sims:
                drawn = np.array([s[name] for s in sims[key]])
                low, mid, high = np.percentile(drawn, [15.87, 50, 84.13])
                places.append(float(np.mean(drawn < got[name]) + np.mean(drawn == got[name]) / 2))
                shifts.append((got[name] - mid) / max((high - low) / 2, 1e-9))
        if places:
            at = np.array(places)
            share = float(np.mean((at >= OUTSIDE) & (at <= 1 - OUTSIDE)))
            width = float(np.std(at) * np.sqrt(12))
            out[name] = {
                "runs": len(at),
                "share": round(share, 2),
                "rank": round(float(np.median(at)), 2),
                "shift": round(float(np.median(shifts)), 2),
                "width": round(width, 2),
                "word": "outside" if share < 0.5 else "too wide" if width < 0.4 else "covered",
            }
    return out


def together(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per ball and test: could a REAL run be one of the simulated, all its numbers at once? Every number may lie inside while no simulated run has them
    together. `apart`: the median over REAL's runs of the distance to the NEAR nearest simulated run, over what 95 % of the simulated runs have to theirs
    (1: as far as the oddest of them); `alike`: the share of REAL's runs under 1. `lost`: REAL's runs without numbers, of any test."""
    kinds: dict[tuple[str, str], tuple[list[list[float]], list[list[float]]]] = {}
    lost: dict[str, int] = {}
    for r in rows:
        if r["numbers"] is not None:
            kinds.setdefault((r["ball"], r["test"]), ([], []))[r["from"] == "real"].append(
                [r["numbers"][k] for k in KEYS]
            )
        elif r["from"] == "real":
            lost[r["ball"]] = lost.get(r["ball"], 0) + 1
    out: dict[str, dict[str, Any]] = {}
    for (ball, test), (sim, real) in sorted(kinds.items()):
        if not real or len(sim) <= 2 * NEAR:
            continue
        s, x = np.array(sim), np.array(real)
        low, high = np.percentile(s, [15.87, 84.13], axis=0)
        unit = np.maximum((high - low) / 2, 1e-9)

        def nearest(a: np.ndarray, k: int, s: np.ndarray = s, unit: np.ndarray = unit) -> np.ndarray:
            return np.sort(np.linalg.norm((a[:, None] - s[None]) / unit, axis=2), axis=1)[:, k - 1]

        far = nearest(x, NEAR) / np.percentile(nearest(s, NEAR + 1), 95)  # (a simulated run is its own nearest)
        out[f"{ball} {test}"] = {
            "runs": len(x),
            "apart": round(float(np.median(far)), 2),
            "alike": round(float(np.mean(far <= 1)), 2),
            "lost": lost.get(ball, 0),
        }
    return out


def _span(text: str) -> list[int]:
    a, _, b = text.partition("-")
    return list(range(int(a), int(b or a) + 1))


def _read(files: list[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for f in files for line in Path(f).read_text().splitlines() if line.startswith("{")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="do", required=True)
    s = sub.add_parser("sim", help="run a test on many drawn machines, a row each")
    s.add_argument("tests", nargs="+", choices=TESTS, metavar="TEST")
    s.add_argument("--truth", default="tennis", help="the ball on the plate (hw/ballsample.py)")
    s.add_argument("--draws", type=_span, default=_span("0-31"), metavar="A-B")
    for name in ("wide", "learned"):
        s.add_argument(
            f"--{name}",
            dest="machine",
            action="store_const",
            const=name,
            help=f"evals/machines.py {name} (else measured)",
        )
    for name in ("ctl", "kf"):
        s.add_argument(f"--{name}", default="", help="as evals.balltests: another law on the same machines")
    r = sub.add_parser("real", help="read recordings, a row each")
    r.add_argument("ball", metavar="NAME=RADIUS_MM")
    r.add_argument("tapes", nargs="+")
    for x in (s, r):
        x.add_argument("-j", type=int, default=0, help="processes (0: what the job was given)")
    c = sub.add_parser("cover", help="where REAL lies in the simulated spread")
    c.add_argument("rows", nargs="+")
    c.add_argument("-o", type=Path)
    a = ap.parse_args(argv)
    if a.do == "cover":
        rows = _read(a.rows)
        table, whole = cover(rows), together(rows)
        print(f"{'':10s} runs  inside  place  shift  width")
        for name, x in table.items():
            print(
                f"{name:10s} {x['runs']:4d}  {x['share']:6.0%}  {x['rank']:5.2f}  {x['shift']:+5.1f}  {x['width']:5.2f}  {x['word']}"
            )
        print(f"\n{'all at once':14s} runs  alike  apart  lost")
        for name, x in whole.items():
            print(f"{name:14s} {x['runs']:4d}  {x['alike']:5.0%}  {x['apart']:5.2f}  {x['lost']:4d}")
        if a.o is not None:
            a.o.write_text(json.dumps({"numbers": table, "together": whole}, indent=1) + "\n")
        return 0
    if a.do == "real":
        ball, _, radius = a.ball.partition("=")
        work, jobs = partial(_real, ball, float(radius)), a.tapes
    else:
        work = partial(_one, balltests.Machine("tennis", a.truth, a.ctl, a.kf), getattr(machines, a.machine or "measured"))
        jobs = [(test, d) for test in a.tests for d in a.draws]
    with procpool.pool(a.j or balltests.workers()) as ex:
        for row in ex.map(work, jobs):
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
