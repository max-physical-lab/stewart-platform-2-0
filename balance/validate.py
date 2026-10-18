"""Checks of the plant (balance/plant.py) against independent references.

1. Platform: the JS sim (web/sim, its own closed-chain dynamics) and the
   host (host/host.py) streaming the same setpoints to the simulated machine
   (host/machine.py) -> the same platform motion (cross_check).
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

import mujoco
import numpy as np

from host.host import Follow, Hold, Host
from host.machine import SimMachine
from host.runner import Runner

from .ball import BALLS
from .plant import Plant

ROOT = Path(__file__).resolve().parent.parent
SETTLE = 0.3  # s the plant rests (at zero, where it boots) before a ball test
SCENARIOS = ("heave", "tilt", "sway", "fast")
G = 9.81


def js_trace(scenario: str, home, rate: float = 800, log_every: float = 5e-3) -> dict:
    """The JS sim's run of a web/sim scenario about home, from rest at zero
    (balance/js_trace.mjs): host targets and pose log."""
    out = subprocess.run(["node", str(ROOT / "balance" / "js_trace.mjs"), scenario, str(rate),
                          str(log_every), ",".join(map(repr, map(float, home)))],
                         capture_output=True, text=True, cwd=ROOT)
    if out.returncode:
        raise RuntimeError(f"balance/js_trace.mjs failed:\n{out.stderr}")
    return json.loads(out.stdout)


def _streamed(ball=None, rate: float = 800) -> tuple[Plant, Host, Runner]:
    """A plant (the bench's fitted ceiling, as the JS sim's), and the host that streams its setpoints to it."""
    p = Plant(ball, vdc=None)
    host = Host(p.rig, rate)
    return p, host, Runner(host, SimMachine(p))


def replay(trace: dict, p: Plant, host: Host, run: Runner) -> tuple[np.ndarray, int]:
    """A plant just booted (_streamed) fed the trace's host targets: its pose
    at each JS log time, and the steps on which a joint range
    (twin/constrain.py) was active (the scenarios are in the motion space
    about home: tests/space.test.mjs)."""
    if p.s:
        raise ValueError(f"replay: the plant has run {p.s} steps; it takes one just booted (_streamed)")
    if not np.allclose(trace["home"], p.home):
        raise ValueError(f"replay: the trace ran about home {trace['home']}, the plant's is {list(p.home)}")
    dt, d = p.m.opt.timestep, p.d
    times = [r["t"] for r in trace["log"]]
    want = {round((t + trace["settle"]) / dt) for t in times}  # JS logs the state after step s at s·dt
    targets, tick = trace["targets"], [0]

    def target(t: float):
        k = min(tick[0], len(targets) - 1)
        if tick[0] < len(targets) and abs(targets[k][0] - t) > 1e-9:
            raise RuntimeError(f"host tick {k} at {t} s, the JS sim's at {targets[k][0]} s")
        tick[0] += 1
        return targets[k][1]

    host.mode = Follow(lambda _: target(p.t))
    poses, limited = [], 0
    while len(poses) < len(times):
        s = p.s
        run.step()
        limited += bool(np.any(d.efc_type[:d.nefc] == mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT))
        if s in want:
            poses.append(p.pose())
    return np.array(poses), limited


def cross_check(scenario: str, rate: float = 800) -> dict:
    """The plant and the JS sim on the same commands: from rest at zero to
    home, then the scenario about it. Its window (t from the scenario's
    start; poses as offsets from home) with the largest |MuJoCo − JS| and
    amplitude per axis; `approach`: the same before it (rest, the move to
    home and the hold; amplitude = home's offset from zero)."""
    p, host, run = _streamed(None, rate)
    trace = js_trace(scenario, p.home, rate)
    mj, limited = replay(trace, p, host, run)
    t = np.array([r["t"] for r in trace["log"]]) - trace["start"]
    keep = t >= -1e-9
    err = np.abs(mj - np.array([r["pose"] for r in trace["log"]]))
    js, mj = np.array([r["pose"] for r in trace["log"]])[keep] - p.home, mj[keep] - p.home
    return {"t": t[keep].tolist(), "js": js.tolist(), "mj": mj.tolist(), "home": p.home.tolist(),
            "err_max": err[keep].max(0).tolist(), "amp": np.abs(js).max(0).tolist(), "limited": limited,
            "approach": {"err_max": err[~keep].max(0).tolist(), "amp": np.abs(p.home).tolist()}}


def roll(ball: str, tilt_deg: float = 5.0, duration: float = 0.3) -> dict:
    """Ball let go at the center of the plate held at roll = tilt: downhill distance."""
    b = BALLS[ball]
    p, host, run = _streamed(ball)
    host.mode = Hold([0, 0, 0, tilt_deg, 0, 0])
    run.advance(0.6)
    p.place_ball((0, 0))
    t0, ts, ss = p.t, [], []
    while p.t < t0 + duration:
        run.step()
        if p.s % 20 == 0:
            ts.append(p.t - t0)
            ss.append(-p.ball_state()["pos"][1])  # roll > 0 lifts +y: downhill is −y
    th = math.radians(p.pose()[3])
    a = 2 * np.polyfit(ts, ss, 2)[0] / 1000
    want = G * (math.sin(th) - b.roll / b.radius * math.cos(th)) / (1 + b.k)
    return {"t": ts, "s": ss, "a": a, "want": want, "tilt": math.degrees(th)}


def bounce(ball: str, drop_mm: float = 30.0, duration: float = 0.5) -> dict:
    """Ball dropped onto the level plate where the plant boots (zero): gap below it over time."""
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
        print(f"{s:6} max |MuJoCo − JS| {np.round(r['err_max'], 4)}  (amplitude {np.round(r['amp'], 2)}; "
              f"joint range active on {r['limited']} steps); zero → home {np.round(r['approach']['err_max'], 4)}")
    for b in BALLS:
        r, q, z = res["roll"][b], res["bounce"][b], res["rest"][b]
        print(f"{b:8} roll a {r['a']:.4f} vs {r['want']:.4f} m/s² ({r['a'] / r['want'] - 1:+.2%}); "
              f"bounce e {q['e']:.3f} (target {q['target']}); rest drift {z['drift']:.4f} mm")
    from .plots import figures  # matplotlib only for the figures
    figures(res, args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
