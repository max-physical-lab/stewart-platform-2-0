"""Checks of the plant (plant/plant.py) against independent references.

1. Platform: the rigid model (mech/rigid.py: the closed-chain dynamics in
   Python, its own derivation) and the plant fed its very F5 commands -> the
   same platform motion (cross_check).
2. Ball, analytic: rolling without slip down a held tilt accelerates at
   g·(sin θ − c_r·cos θ)/(1 + k), c_r = rolling coefficient / radius (roll);
   a drop rebounds to e² of its height (bounce); a ball left at rest on the
   level plate stays (rest).

    uv run python -m evals.validate [-o DIR]  (default: core/paths.out_dir("balance"))

writes validation JSON and the figures (evals/plots.py). The tests
(tests/test_balance_plant.py) assert the same quantities.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import mujoco
import numpy as np

from core import paths
from host.session.host import Hold, Host
from host.emu.cmachine import CMachine
from host.base.rate import HOST_HZ
from host.session.runner import Runner
from host.session import scenarios as sim_scenarios
from twin.massmodel import mech_model
from kin.crank import CrankIK
from mech.rigid import simulate
from space.tracked_platform import Platform
from space.scene import load_scene

from hw.ball import BALLS
from hw.ballsample import resolve
from plant.plant import Plant
from hw.servo import load
from core.profile import min_jerk
from core.units import G_M as G

SETTLE = 0.3  # s the plant rests (at zero, where it boots) before a ball test
RIGID_SPEED = 3000  # RPM: mech/rigid.py RigidSim's F5 speed (rigid_trace runs it at its default)
ROLL_V = 30.0  # mm/s: how fast `roll` sends its ball off (let go, one with a breakaway may stay)
ROUND = "{}:relief=0".format  # a ball as the references have it: an uneven one rolls on its own slopes
SCENARIOS = ("heave", "tilt", "sway", "fast")


APPROACH, HOLD = 0.5, 0.5  # s: the rigid run's min-jerk line from zero to home, then the hold there


def rigid_trace(scenario: str, home, rate: float = HOST_HZ, log_every: float = 5e-3) -> dict:
    """The rigid model's run of a host script about home:
    at rest at zero, where the plant boots, it settles 0.3 s, moves to home along a
    min-jerk line in APPROACH s, holds HOLD s, then runs the script as offsets from
    home. {targets: [[t, pose] per host tick, t from the run's start, scheduled as
    the model does: the first servo step at or after each 1/rate tick], log: [{t,
    pose}] (t from the settle's end), dt, home, settle, start (the script's start
    on the log's clock)}: another plant can be fed the very same commands."""
    sc, home, zero, start, settle = (
        sim_scenarios.SCENARIOS[scenario],
        np.asarray(home, float),
        np.zeros(6),
        APPROACH + HOLD,
        0.3,
    )
    if sc.push:
        raise ValueError(f"scenario {scenario}: need one without a push")

    def run(t: float) -> np.ndarray:
        if t >= start:
            return home + sc.trajectory(t - start)
        u = min(t / APPROACH, 1.0)
        return home * min_jerk(u)[0]

    s, servo = load_scene(meshes="render"), load()[0]  # the rigid model's masses: the render meshes
    res = simulate(
        Platform(s.rig),
        mech_model(s.meshes, s.catalog, s.rig),
        servo,
        zero,
        run,
        start + sc.duration,
        settle=settle,
        log_every=log_every,
        rate=rate,
    )
    targets, step, nxt = [], 0, 0.0
    while step * servo["dt"] <= settle + start + sc.duration + 1e-12:
        t = step * servo["dt"]
        if t >= nxt - 1e-12:
            nxt += 1 / rate
            targets.append([t, (zero if t - settle < 0 else run(t - settle)).tolist()])
        step += 1
    return {
        "targets": targets,
        "log": [{"t": r["t"], "pose": r["pose"]} for r in res["log"]],
        "dt": servo["dt"],
        "home": home.tolist(),
        "settle": settle,
        "start": start,
    }


def _streamed(ball=None, rate: float = HOST_HZ) -> tuple[Plant, Host, Runner]:
    """A plant (the bench's fitted ceiling, as the recorded rigid model's) on the G474's own firmware, booted (host/emu/cmachine.py: as
    the bench boots it, 0.1 s of plant time), and the host that streams its setpoints to it."""
    m = CMachine(ball, vdc=None).boot()
    host = Host(m.plant.rig, rate)
    m.calibrate_host(host)
    return m.plant, host, Runner(host, m)


def replay(trace: dict, p: Plant) -> tuple[np.ndarray, int]:
    """A plant at rest at zero (Plant(..., vdc=None)) fed the rigid model's
    very commands (mech/rigid.py RigidSim STEP: at each of its host ticks, an F5
    of the crank targets to every drive, speed RIGID_SPEED, acc 0; no host, no
    firmware between: what is checked is the plant): its pose at each of the
    trace's log times, and the steps on which a joint range (space/constrain.py)
    was active (the scenarios are in the motion space about home:
    tests/test_space_assets.py)."""
    if p.s:
        raise ValueError(f"replay: the plant has run {p.s} steps; it takes one at rest at zero")
    if not np.allclose(trace["home"], p.home):
        raise ValueError(f"replay: the trace ran about home {trace['home']}, the plant's is {list(p.home)}")
    dt, d, ik = p.m.opt.timestep, p.d, CrankIK(p.rig)
    if abs(dt - trace["dt"]) > 1e-12:
        raise ValueError(f"replay: the plant steps {dt} s, the rigid model {trace['dt']} s")
    times = [r["t"] for r in trace["log"]]
    want = {round((t + trace["settle"]) / dt) for t in times}  # the model logs the state after step s at s·dt
    targets, k, q = trace["targets"], 0, p.q0
    poses, limited = [], 0
    while len(poses) < len(times):
        s = p.s
        if (
            k < len(targets) and round(targets[k][0] / dt) == s
        ):  # (the rigid model's tick: the first servo step at or after it)
            q = ik.solve(targets[k][1], q)
            p.f5(p.ratio * (q - p.q0), RIGID_SPEED, 0)
            k += 1
        p.step()
        limited += bool(np.any(d.efc_type[: d.nefc] == mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT))
        if s in want:
            poses.append(p.pose())
    return np.array(poses), limited


def cross_check(scenario: str, rate: float = HOST_HZ) -> dict:
    """The plant and the rigid model on the same commands: from rest at zero to
    home, then the scenario about it. Its window (t from the scenario's
    start; poses as offsets from home) with the largest |MuJoCo − rigid| and
    amplitude per axis; `approach`: the same before it (rest, the move to
    home and the hold; amplitude = home's offset from zero)."""
    p = Plant(None, vdc=None)
    trace = rigid_trace(scenario, p.home, rate)
    mj, limited = replay(trace, p)
    t = np.array([r["t"] for r in trace["log"]]) - trace["start"]
    keep = t >= -1e-9
    err = np.abs(mj - np.array([r["pose"] for r in trace["log"]]))
    rigid, mj = np.array([r["pose"] for r in trace["log"]])[keep] - p.home, mj[keep] - p.home
    return {
        "t": t[keep].tolist(),
        "rigid": rigid.tolist(),
        "mj": mj.tolist(),
        "home": p.home.tolist(),
        "err_max": err[keep].max(0).tolist(),
        "amp": np.abs(rigid).max(0).tolist(),
        "limited": limited,
        "approach": {"err_max": err[~keep].max(0).tolist(), "amp": np.abs(p.home).tolist()},
    }


def roll(ball: str, tilt_deg: float = 5.0, duration: float = 0.3) -> dict:
    """Ball sent downhill at ROLL_V from the center of the plate held at roll = tilt: downhill distance."""
    b = resolve(ROUND(ball))
    p, host, run = _streamed(b)
    host.mode = Hold([0, 0, 0, tilt_deg, 0, 0])
    run.advance(p.t + 0.6)  # (from the booted machine's time, not from 0)
    p.place_ball((0, 0), 0.0, (0, -ROLL_V, 0))
    run.advance(p.t + 0.02)  # (it slides at first: placed without spin)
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
    return {"t": ts, "gap": gaps, "apex": apex, "e": math.sqrt(apex / drop_mm), "target": BALLS[ball].restitution}


def rest(ball: str, duration: float = 1.0) -> dict:
    """Ball left at the center of the level plate: how far it wanders (mm)."""
    p = Plant(resolve(ROUND(ball)))
    p.advance(SETTLE)
    p.place_ball((0, 0))
    p.advance(p.t + duration)
    s = p.ball_state()
    return {"drift": float(np.hypot(*s["pos"][:2])), "gap": float(s["pos"][2])}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    res = {
        "cross": {s: cross_check(s) for s in SCENARIOS},
        "roll": {b: roll(b) for b in BALLS},
        "bounce": {b: bounce(b) for b in BALLS},
        "rest": {b: rest(b) for b in BALLS},
    }
    (args.out / "validation.json").write_text(json.dumps(res))
    for s, r in res["cross"].items():
        print(
            f"{s:6} max |MuJoCo − rigid| {np.round(r['err_max'], 4)}  (amplitude {np.round(r['amp'], 2)}; "
            f"joint range active on {r['limited']} steps); zero → home {np.round(r['approach']['err_max'], 4)}"
        )
    for b in BALLS:
        r, q, z = res["roll"][b], res["bounce"][b], res["rest"][b]
        print(
            f"{b:8} roll a {r['a']:.4f} vs {r['want']:.4f} m/s² ({r['a'] / r['want'] - 1:+.2%}); "
            f"bounce e {q['e']:.3f} (target {q['target']}); rest drift {z['drift']:.4f} mm"
        )
    from evals.plots import figures  # matplotlib only for the figures  # lazy: defers matplotlib

    figures(res, args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
