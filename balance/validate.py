"""Checks of the plant (balance/plant.py) against independent references.

1. Platform: the JS sim (web/sim, its own closed-chain dynamics) fed the
   same F5 stream -> the same platform motion (cross_check).
2. Ball, analytic: rolling without slip down a held tilt accelerates at
   g·(sin θ − c_r·cos θ)/(1 + k), c_r = rolling coefficient / radius (roll);
   a drop rebounds to e² of its height (bounce); a ball left at rest on the
   level plate stays (rest).

    uv run python -m balance.validate [-o design/out/balance]

writes validation.json and the figures (balance/plots.py). The tests
(tests/test_balance_plant.py) assert the same quantities.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from pathlib import Path

import numpy as np

from .ball import BALLS
from .plant import Plant

ROOT = Path(__file__).resolve().parent.parent
SETTLE = 0.3  # s at home before a scenario (web/sim simulate's default)
SCENARIOS = ("heave", "tilt", "sway", "fast")
G = 9.81


def js_trace(scenario: str, rate: float = 800, log_every: float = 5e-3) -> dict:
    """The JS sim's run of a web/sim scenario: host targets and pose log."""
    out = subprocess.run(["node", str(ROOT / "balance" / "js_trace.mjs"), scenario, str(rate),
                          str(log_every)], capture_output=True, text=True, cwd=ROOT)
    if out.returncode:
        raise RuntimeError(f"balance/js_trace.mjs failed:\n{out.stderr}")
    return json.loads(out.stdout)


def replay(trace: dict, rate: float = 800, ball=None) -> np.ndarray:
    """The plant fed the trace's host targets: its pose at each JS log time."""
    p = Plant(ball, rate=rate)
    dt = p.m.opt.timestep
    times = [r["t"] for r in trace["log"]]
    want = {round((t + SETTLE) / dt) for t in times}  # JS logs the state after step s at s·dt
    targets, tick, poses = trace["targets"], 0, []
    while len(poses) < len(times):
        if tick < len(targets) and p.t >= p.next_host - 1e-12:
            if abs(targets[tick][0] - p.t) > 1e-9:
                raise RuntimeError(f"host tick {tick} at {p.t} s, the JS sim's at {targets[tick][0]} s")
            p.command(targets[tick][1])
            tick += 1
        s = p.s
        p.step()
        if s in want:
            poses.append(p.pose())
    return np.array(poses)


def cross_check(scenario: str, rate: float = 800) -> dict:
    trace = js_trace(scenario, rate)
    js = np.array([r["pose"] for r in trace["log"]])
    mj = replay(trace, rate)
    keep = np.array([r["t"] >= 0 for r in trace["log"]])
    err = np.abs(mj - js)[keep]
    return {"t": [r["t"] for r in trace["log"]], "js": js.tolist(), "mj": mj.tolist(),
            "err_max": err.max(0).tolist(), "amp": np.abs(js[keep]).max(0).tolist()}


def roll(ball: str, tilt_deg: float = 5.0, duration: float = 0.3) -> dict:
    """Ball let go at the center of the plate held at roll = tilt: downhill distance."""
    b = BALLS[ball]
    p = Plant(ball)
    p.command([0, 0, 0, tilt_deg, 0, 0])
    p.advance(0.6)
    p.place_ball((0, 0))
    t0, ts, ss = p.t, [], []
    while p.t < t0 + duration:
        p.step()
        if p.s % 20 == 0:
            ts.append(p.t - t0)
            ss.append(-p.ball_state()["pos"][1])  # roll > 0 lifts +y: downhill is −y
    th = math.radians(p.pose()[3])
    a = 2 * np.polyfit(ts, ss, 2)[0] / 1000
    want = G * (math.sin(th) - b.roll / b.radius * math.cos(th)) / (1 + b.k)
    return {"t": ts, "s": ss, "a": a, "want": want, "tilt": math.degrees(th)}


def bounce(ball: str, drop_mm: float = 30.0, duration: float = 0.5) -> dict:
    """Ball dropped onto the plate held at home: gap below it over time."""
    p = Plant(ball)
    p.advance(SETTLE)
    p.place_ball(height_mm=drop_mm)
    t0, ts, gaps = p.t, [], []
    while p.t < t0 + duration:
        p.step()
        if p.s % 10 == 0:
            ts.append(p.t - t0)
            gaps.append(p.ball_state()["pos"][2])
    g = np.array(gaps)
    first = int(np.argmax(g < 0.01))  # first touch
    apex = float(g[first:].max())
    return {"t": ts, "gap": gaps, "apex": apex, "e": math.sqrt(apex / drop_mm),
            "target": BALLS[ball].restitution}


def rest(ball: str, duration: float = 1.0) -> dict:
    """Ball left at the center of the level plate: how far it wanders (mm)."""
    p = Plant(ball)
    p.advance(SETTLE)
    p.place_ball((0, 0))
    p.advance(p.t + duration)
    s = p.ball_state()
    return {"drift": float(np.hypot(*s["pos"][:2])), "gap": float(s["pos"][2])}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "design" / "out" / "balance")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    res = {"cross": {s: cross_check(s) for s in SCENARIOS},
           "roll": {b: roll(b) for b in BALLS}, "bounce": {b: bounce(b) for b in BALLS},
           "rest": {b: rest(b) for b in BALLS}}
    (args.out / "validation.json").write_text(json.dumps(res))
    for s, r in res["cross"].items():
        print(f"{s:6} max |MuJoCo − JS| {np.round(r['err_max'], 4)}  (amplitude {np.round(r['amp'], 2)})")
    for b in BALLS:
        r, q, z = res["roll"][b], res["bounce"][b], res["rest"][b]
        print(f"{b:8} roll a {r['a']:.4f} vs {r['want']:.4f} m/s² ({r['a'] / r['want'] - 1:+.2%}); "
              f"bounce e {q['e']:.3f} (target {q['target']}); rest drift {z['drift']:.4f} mm")
    from .plots import figures  # matplotlib only for the figures
    figures(res, args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
