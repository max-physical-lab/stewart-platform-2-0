"""The G474's delivery designs compared on the machine model
(docs/hardware/g474-delivery.md §3): `uv run python -m host.delivery_study
[-j n] [--seeds 1,2,3]` -> design/out/delivery/compare.json and a table
(heavy: sh tools/lane.sh <n> …).

Each design (DESIGNS: host/fwsend.py's parameters) runs SCENARIOS on the
live machine (clocked drives, G474, USB without its rare hiccups, as the
chatter budget is measured: host/delivery.py) for each clock draw (seed:
drives' clocks, the G474 timer's phase, the USB draws), every plant step
recorded (the Python step), over each scenario's window:
- ripple: the motor torque J0·α less its 20 ms mean, RMS and peak (mN·m);
- hf: the torque's band above HF Hz, RMS (mN·m; the vibration and noise
  proxy) and its strongest line (Hz);
- jerk: the cranks' d³q/dt³ RMS (rad/s³, MuJoCo's qacc differenced);
- track: crank vs the host's command at the same time, RMS and max (mrad),
  and the common delay that fits it best with the RMS left (ms, mrad);
- load: the drives' peak load (1 = saturated).
First each design's chatter budget, measured as host/delivery.py measures
the G474's own (`measure`), and what it allows: the stream speed W (crank
RPM, host/streambudget.py StreamBudget) and the full-speed test move's T (s). The
comparison runs every design on the same motion, planned (homing, the
move, the drag's stream) at the first design's budget (the timer's: what
the machine did before); then each design runs the move and the drag
planned at its own budget ("own": does its budget hold on its machine?).
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

import numpy as np

from balance.plant import Plant
from space.cores import workers

from . import plan, usb
from .delivery import RATE, F5_RPM, WINDOW, measure, quiet_usb
from .dynamics import Dynamics
from .host import Follow, Host
from .machine import SimMachine, machine_clocks
from .motion import Motion
from .runner import Runner
from .scripts import SCRIPTS
from .scriptrun import ScriptRun
from .streambudget import StreamBudget

OUT = Path(__file__).resolve().parent.parent / "design" / "out" / "delivery"
DESIGNS = {
    "A timer": {"delivery": "timer"},
    "B playout": {"delivery": "playout"},
    "C locked 1/3": {"delivery": "locked"},  # F5 on 1 of 3 ticks: the default (3 drives a bus: g474-delivery §0)
    "C locked 4/5": {"delivery": "locked", "pattern": 5, "f5n": 4},  # the 2-drive-a-bus design: 804 F5/s a drive
    "C locked 7/8": {"delivery": "locked", "pattern": 8, "f5n": 7},
    "C locked 2/4": {"delivery": "locked", "pattern": 4, "f5n": 2},
    "C' locked 9/10": {"delivery": "locked", "pattern": 10},
    "D locked 4/5 + speed cap": {"delivery": "locked", "shape": (1.0, 20)},
    "C float": {"delivery": "locked", "quant": None},  # the targets as floats (the sim before B9)
    "C round": {"delivery": "locked", "quant": "round"},  # the targets in whole absAxis counts (B9: the default)
    "C shaped": {"delivery": "locked", "quant": "shape"},  # ... the rounding's residual carried to the next frame
}
SCENARIOS = ("sweep", "sway", "fast", "move", "drag", "creep", "hold")
FROM, TO = np.zeros(6), np.array([15, -10, 12, 8, -5, 10.0])  # tests/test_host_motion.py's full-speed move
HELD = np.array([3.0, -2, 1, 1.5, -0.7, 2])  # the hold's pose
DRAG = ((0.05, [20, 0, 0, 0, 0, 0]), (0.6, [-20, 0, 0, 0, 0, 0]))  # (host s, slider pose)
HF = 50.0  # Hz
LEAD = 0.3  # s held at pose 0 before a scenario starts (the drives locked: host/fwsend.py)


def _setup(scenario: str, rig: dict, host: Host, runner: Runner, p: Plant) -> tuple[float, float]:
    """The host's mode for `scenario`, from LEAD s on (holding pose 0 till then: the drives'
    ticks known, as on a machine that has been on); -> its window (plant s)."""
    def at(t, mode):
        runner.at(t, lambda _p: setattr(host, "mode", mode() if callable(mode) else mode))
    if scenario == "sweep":  # host/delivery.py's
        at(LEAD, lambda: Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))]))
        return LEAD + 0.5, LEAD + 2.5
    if scenario in ("sway", "fast"):
        home = plan.plan_move(Dynamics(rig), RATE, host.setpoint, p.home, 0.5)
        t0 = LEAD + 1 / RATE
        at(LEAD, ScriptRun(scenario, home, t0))
        start = t0 + home.T
        return start + 0.1, start + SCRIPTS[scenario].duration
    if scenario == "creep":  # slow: the motors under 1 rad/s, a count or two per frame (where whole counts tell)
        at(LEAD, lambda: Follow(lambda t: [0, 0, 2 * (1 - np.cos(np.pi / 2 * t)), 0, 0, 0]))
        return LEAD + 0.5, LEAD + 3.0
    if scenario == "hold":  # a pose off 0 reached, then held: the F5s repeat one target (not a whole count)
        m = plan.plan_move(Dynamics(rig), RATE, FROM, HELD, 1)
        at(LEAD, lambda: Follow(m, m.T))
        return LEAD + m.T + 0.2, LEAD + m.T + 1.2
    if scenario == "move":
        m = plan.plan_move(Dynamics(rig), RATE, FROM, TO, 1)
        at(LEAD, lambda: Follow(m, m.T))
        return LEAD, LEAD + m.T + 0.05
    motion = Motion(rig, RATE)
    at(LEAD, motion)
    for t, pose in DRAG:
        runner.at(LEAD + t, lambda _p, pose=pose: motion.stream(pose))
    return LEAD + DRAG[0][0], LEAD + DRAG[-1][0] + 0.7


def run(design: str, scenario: str, seed: int, spread: float) -> dict:
    """One run, its motion planned with the chatter `spread` (s)."""
    with mock.patch.object(plan, "delivery_spread", lambda rate: spread):
        return _run(design, scenario, seed)


def _run(design: str, scenario: str, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant(None, clocks=clocks, fast=False)  # the Python step: every step recorded (same bits)
    m = SimMachine(p, speed=F5_RPM, tim=tim, **DESIGNS[design])
    host = Host(p.rig, RATE)
    link = usb.Link(np.random.default_rng(rng.integers(2**63)), (tim[0], p.t + tim[1]), m.status())
    runner = Runner(host, m, link=link)
    t0, t1 = _setup(scenario, p.rig, host, runner, p)
    rec, cmd, step, tick = [], [], p.step, host.tick

    def recorded():
        step()
        rec.append((p.t, *p.alpha, *(p.cranks()[0] - p.q0), *p.d.qacc[p.a_dof]))

    def ticked(t, status):
        q = tick(t, status)
        cmd.append((t, *q))
        return q
    p.step, host.tick = recorded, ticked
    with quiet_usb():
        runner.advance(t1 + WINDOW * p.servo_p["dt"])
    fw = m.fw
    out = metrics(np.array(rec), np.array(cmd), p.j0, p.servo_p["dt"], t0, t1)
    return {**out, "design": design, "scenario": scenario, "seed": seed, "load": float(p.take_load().max()),
            "skips": int(fw.skips.sum()), "locked": bool(fw.locked().all())}


def metrics(rec: np.ndarray, cmd: np.ndarray, j0: float, dt: float, t0: float, t1: float) -> dict:
    n = (rec.shape[1] - 1) // 3
    t, tau = rec[:, 0], j0 * rec[:, 1:1 + n] * 1e3  # mN·m
    q, qa = rec[:, 1 + n:1 + 2 * n], rec[:, 1 + 2 * n:]
    kernel = np.ones(WINDOW) / WINDOW
    mean = np.array([np.convolve(c, kernel, mode="same") for c in tau.T]).T
    w = (t >= t0) & (t <= t1)
    w[:WINDOW], w[-WINDOW:] = False, False
    rip = (tau - mean)[w]
    seg = tau[w] - tau[w].mean(0)
    F = np.fft.rfft(seg * np.hanning(len(seg))[:, None], axis=0)
    f = np.fft.rfftfreq(len(seg), dt)
    P = (np.abs(F) ** 2).sum(1)
    hf = f > HF
    scale = 2 / (len(seg) * (np.hanning(len(seg)) ** 2).mean() * len(seg))  # Parseval, Hann-weighted
    jerk = np.diff(qa, axis=0)[w[1:]] / dt
    ref = np.array([np.interp(t[w], cmd[:, 0], cmd[:, 1 + i]) for i in range(n)]).T
    err = (q[w] - ref) * 1e3
    delays = np.arange(0, 8.01, 0.1) * 1e-3
    fit = [np.sqrt(np.mean((q[w] - np.array([np.interp(t[w] - d, cmd[:, 0], cmd[:, 1 + i])
                                              for i in range(n)]).T) ** 2)) * 1e3 for d in delays]
    k = int(np.argmin(fit))
    return {"ripple_rms": float(np.sqrt((rip ** 2).mean())), "ripple_peak": float(np.abs(rip).max()),
            "hf_rms": float(np.sqrt(P[hf].sum() * scale / n)), "hf_line": float(f[hf][np.argmax(P[hf])]),
            "jerk_rms": float(np.sqrt((jerk ** 2).mean())), "track_rms": float(np.sqrt((err ** 2).mean())),
            "track_max": float(np.abs(err).max()), "delay": float(delays[k] * 1e3), "track_fit": float(fit[k])}


def _task(a):
    return run(*a)


def allowed(spread: float, rig: dict) -> dict:
    """W (crank RPM) and the test move's T (s) a measured chatter spread allows."""
    with mock.patch.object(plan, "delivery_spread", lambda rate: spread):
        W = StreamBudget(Dynamics(rig), RATE).W
        T = plan.plan_move(Dynamics(rig), RATE, FROM, TO, 1).T
    return {"W": float(W * 60 / (2 * np.pi)), "T": float(T)}


def by_scenario(js: dict, cols=("ripple_rms", "hf_rms", "hf_line", "track_rms")) -> str:
    """The common runs per scenario × design: each metric's mean over the seeds."""
    rows = ["| scenario | design | " + " | ".join(cols) + " |", "|" + "---|" * (len(cols) + 2)]
    for sc in js["scenarios"]:
        for d in js["designs"]:
            rs = [r for r in js["runs"] if r["design"] == d and r["scenario"] == sc and r["plan"] == "common"]
            rows.append(f"| {sc} | {d} | " + " | ".join(f"{np.mean([r[c] for r in rs]):.3g}" for c in cols) + " |")
    return "\n".join(rows)


def table(js: dict, which: str = "common") -> str:
    """Per design over its runs (`which` plan): the mean of each metric (the peaks and the load: the max)."""
    cols = ("ripple_rms", "ripple_peak", "hf_rms", "jerk_rms", "track_rms", "track_fit", "delay", "load")
    rows = ["| design | " + " | ".join(cols) + " | skips | spread ms | peak 1/s | W rpm | T s |",
            "|" + "---|" * (len(cols) + 6)]
    for d in js["designs"]:
        rs = [r for r in js["runs"] if r["design"] == d and r["plan"] == which]
        agg = [max(r[c] for r in rs) if c in ("ripple_peak", "load") else float(np.mean([r[c] for r in rs]))
               for c in cols]
        b = js["budget"].get(d, {})
        tail = [b.get("spread", np.nan) * 1e3, b.get("peak", np.nan), b.get("W", np.nan), b.get("T", np.nan)]
        rows.append(f"| {d} | " + " | ".join(f"{x:.3g}" for x in agg) + f" | {sum(r['skips'] for r in rs)} | "
                    + " | ".join(f"{x:.3g}" for x in tail) + " |")
    return "\n".join(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("-j", "--workers", type=int, default=None, help="default: space/cores.py")
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--designs", default=",".join(DESIGNS), help="comma-separated keys of DESIGNS")
    ap.add_argument("--scenarios", default=",".join(SCENARIOS), help="comma-separated SCENARIOS")
    ap.add_argument("--name", default="compare", help="-> design/out/delivery/<name>.{json,md}")
    a = ap.parse_args()
    n = a.workers or workers()
    seeds, designs, scenarios = [int(s) for s in a.seeds.split(",")], a.designs.split(","), tuple(a.scenarios.split(","))
    rig = json.loads((Path(plan.__file__).resolve().parent.parent / "web" / "assets" / "rig.json").read_text())
    budget = {}
    for d in designs:
        js = measure(n, **DESIGNS[d])
        budget[d] = {"spread": js["spread"], "peak": js["peak"], **allowed(js["spread"], rig)}
        print(d, budget[d], flush=True)
    common = budget[designs[0]]["spread"]
    tasks = [(d, s, k, common) for d in designs for s in scenarios for k in seeds]
    tasks += [(d, s, k, budget[d]["spread"]) for d in designs for s in ("move", "drag") if s in scenarios for k in seeds]
    with ProcessPoolExecutor(n) as ex:
        runs = list(ex.map(_task, tasks))
    k = len(designs) * len(scenarios) * len(seeds)  # the common runs come first
    for j, r in enumerate(runs):
        r["plan"] = "common" if j < k else "own"
    out = {"designs": {d: {k: list(v) if isinstance(v, tuple) else v for k, v in DESIGNS[d].items()} for d in designs},
           "scenarios": scenarios, "seeds": seeds, "plan_spread": common, "runs": runs, "budget": budget,
           "source": "host/delivery_study.py"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{a.name}.json").write_text(json.dumps(out, indent=1))
    text = (f"common motion (planned at {common * 1e3:.2f} ms)\n\n{table(out)}\n\nown budget (move, drag)\n\n{table(out, 'own')}\n"
            f"\nby scenario (common)\n\n{by_scenario(out)}\n")
    (OUT / f"{a.name}.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
