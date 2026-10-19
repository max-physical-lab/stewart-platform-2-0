"""Scripted runs on the simulated machine, summarized (was design/sim.mjs on web/sim).

    uv run python -m mech.sim [scenario[:key=value,…] …]   (default: all)
    uv run python -m mech.sim --rigid [--design r,beta[,e[,radius]]] [scenario…]   (mech/rigidrun.py)

Each scenario is the host's script (host/scripts.py) on the machine the pages
drive (mech/machine.py: the MuJoCo plant, clocked SERVO42D drives, the G474
firmware, the PC's tick over USB), booted and on at pose 0: the host's move
home (motion_space.json's), then the script as offsets from it. Keys:
  rate   the host's tick (Hz; default host/rate.py; the machine takes only the rate its delivery was measured
         at, host/delivery.py; --rigid takes any); the firmware's F5 timer stays 800 Hz
  speed  the firmware's F5 speed field (RPM; default host/plan.py RPM_MAX), acc its acc (0–255; default 0)
  J0     the rotor inertia (g·cm²): the plant's alone, its torque and power ceilings stay in N·m, W
  skew   the seed of the machine's draws: each drive's clock (period ±0.5 %, phase: the
         an F5 served td − 0.09 … td + 0.90 ms after its send: balance/drive.py), the G474's timer, the USB link; default the agent
         page's draw (host/simulate.py: crc32 of the scenario's name)
  fill   refused: the plant's masses are stewart.xml's (B-rep, materials.json's print.fill)
-> design/out/sim_<scenario>[_<key><value>…].json: {simulator: mech.sim, design, home, machine,
log, ratio, q0, saturation, stats}; log rows every ms from 0.3 s before the script to its end, t from the
script's start: pose (true), target (the host's setpoint), q, qTarget (rad, from home's
crank angles), qd, motorTorque, torqueRange and load (per leg over the ms, every plant
step), gravity and velocityTorque (the host's model at the true pose, host/dynamics.py),
wrench (push scenarios). stats over every plant step from the script's start.
"""

from __future__ import annotations

import json
import math
import sys
import time
import zlib
from pathlib import Path

import numpy as np

from balance.kin import CrankIK
from design.variant import current_design
from host.delivery import check_rate
from host.dynamics import Dynamics
from host.plan import RPM_MAX
from host.rate import RATE
from host.scripts import SCRIPTS
from space.jsjson import number

from .machine import Run
from .simsummary import summary

ROOT = Path(__file__).resolve().parent.parent
ASSETS, OUT = ROOT / "web" / "assets", ROOT / "design" / "out"
KEYS = ("rate", "speed", "acc", "J0", "fill", "skew")
CHECKS = (  # key, valid, what it wants: every option checked before any run
    ("rate", lambda x: 0 < x <= 1e4, "0 < rate <= 10000 Hz (the plant step)"),
    ("speed", lambda x: x > 0, "speed > 0 RPM"),
    ("acc", lambda x: x == int(x) and 0 <= x <= 255, "an integer 0–255"),
    ("J0", lambda x: x > 0, "J0 > 0 g·cm²"),
    ("skew", lambda x: x == int(x) and x >= 0, "a seed: an integer >= 0"),
)
LOG = 1e-3  # s, log period
PRE = 0.3  # s logged before the script: the tail of the host's move home (the script starts as it ends)
ABS0_SEED = 0  # the machine's magnets: host/simulate.py's Live(seed=0)
SIMULATOR = "mech.sim"
DESIGN = ("--design: a plate design has no machine: the plant is stewart.xml, built from the CAD's B-rep "
          "(twin/mjcf.py) and constrained by its own motion space (npm run space); design/variant.py moves the "
          "kinematics and the meshes only. Run designs on the rigid model: --rigid --design …")


def parse(arg: str, rigid: bool = False) -> tuple[str, dict, str]:
    """scenario[:k=v,…] -> (name, options, tag); fill only on the rigid model."""
    name, _, kv = arg.partition(":")
    if name not in SCRIPTS:
        raise SystemExit(f"unknown scenario {name}: {list(SCRIPTS)}")
    opts = {}
    for x in filter(None, kv.split(",")):
        k, _, v = x.partition("=")
        try:
            val = float(v)
        except ValueError:
            val = math.nan
        if k not in KEYS or not math.isfinite(val):
            raise SystemExit(f"bad option {x}")
        opts[k] = val
    for k, ok, want in CHECKS:
        if k in opts and not ok(opts[k]):
            raise SystemExit(f"{arg}: {k} {number(opts[k])}: want {want}")
    if "rate" in opts and not rigid:
        try:
            check_rate(opts["rate"])  # every Run plans its move home on the delivery measured at one rate
        except ValueError as e:
            raise SystemExit(f"{arg}: {e}") from None
    if "fill" in opts and not 0 < opts["fill"] <= 1:
        raise SystemExit(f"{arg}: fill {number(opts['fill'])}: want 0 < fill <= 1")
    if "fill" in opts and not rigid:
        raise SystemExit("fill: the plant weighs stewart.xml's bodies (B-rep, twin/materials.json print.fill): "
                         "set the fill there and `npm run build`")
    return name, opts, "_".join([name, *(f"{k}{number(v)}" for k, v in opts.items())])


def simulate(rig: dict, home: list, name: str, opts: dict, model: Dynamics) -> dict:
    """One scenario on a new machine (its planner too: the move home does not depend on
    the runs before it) -> the sim file's content (+ cost)."""
    rate = opts.get("rate", RATE)
    seed = int(opts["skew"]) if "skew" in opts else zlib.crc32(name.encode())
    abs0 = np.random.default_rng(ABS0_SEED).uniform(0, 2 * np.pi, 6)
    j0 = opts["J0"] * 1e-7 if "J0" in opts else None
    t_build = time.perf_counter()
    run = Run(rig, name, np.random.default_rng(seed), abs0, rate=rate, speed=opts.get("speed", RPM_MAX),
              acc=int(opts.get("acc", 0)), j0=j0)
    p, host, sc = run.plant, run.host, run.script.script
    q_home = CrankIK(rig).solve(home)
    log, t_model, t0 = [], 0.0, time.perf_counter()
    k0 = -round(min(PRE, run.start) / LOG)
    for k in range(k0, round(sc.duration / LOG) + 1):
        run.runner.advance(run.start + k * LOG)
        if host.lost or host.power != "on" or host.mode is not run.script:  # as host/live.py _power drops it
            why = host.lost or (f"the machine is {host.power}" if host.power != "on" else type(host.mode).__name__)
            raise RuntimeError(f"{name}: the machine left the script: {why}")
        pose, (q, qd) = p.pose(), p.cranks()
        tm = time.perf_counter()
        dyn = model.model(pose, qd)
        t_model += time.perf_counter() - tm
        env = p.take_envelope()
        row = {"t": round(p.t - run.start, 9), "target": host.setpoint.tolist(), "pose": pose.tolist(),
               "q": (q - q_home).tolist(), "qTarget": (host.q - q_home).tolist(), "qd": qd.tolist(),
               "motorTorque": (p.j0 * p.alpha).tolist(), "torqueRange": env["range"].tolist(),
               "load": env["load"].tolist(), "gravity": dyn["g"].tolist(), "velocityTorque": dyn["h"].tolist()}
        if sc.push:
            row["wrench"] = p.wrench.tolist()
        log.append(row)
    wall = time.perf_counter() - t0
    machine = {"seed": seed, "rate": rate, "speed": opts.get("speed", RPM_MAX),
               "acc": int(opts.get("acc", 0)),
               "j0": p.j0, "drives": [list(c) for c in run.clocks], "f5Timer": list(run.tim)}
    cost = {"steps": p.s, "wallS": wall, "buildS": t0 - t_build, "modelS": t_model,
            "usPerStep": 1e6 * (wall - t_model) / p.s, "plantUsPerStep": 1e6 * p.wall / p.s}
    return {"simulator": SIMULATOR, "home": home, "machine": machine, "log": log, "ratio": p.ratio, "q0": q_home.tolist(),
            "saturation": p.j0 * p.servo_p["amax"], "stats": p.stats(), "cost": cost}


def main(argv: list[str]) -> None:
    if "--rigid" in argv:
        from .rigidrun import main as rigid  # noqa: PLC0415
        rigid([a for a in argv if a != "--rigid"], parse, OUT)
        return
    if "--design" in argv:
        raise SystemExit(DESIGN)
    rig = json.loads((ASSETS / "rig.json").read_text())
    space = json.loads((ASSETS / "motion_space.json").read_text())
    if not space.get("home"):
        raise SystemExit("motion_space.json has no home: run `npm run space`")
    home, design = space["home"]["pose"], current_design(rig)
    runs = [parse(a) for a in (argv or list(SCRIPTS))]  # every argument checked before any run
    model = Dynamics(rig)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, opts, tag in runs:
        res = simulate(rig, home, name, opts, model)
        cost = res.pop("cost")
        (OUT / f"sim_{tag}.json").write_text(json.dumps({"design": design, **res}))
        print(json.dumps({**summary(tag, res), "seed": res["machine"]["seed"],
                          "ms": round(1e3 * (cost["buildS"] + cost["wallS"])),
                          "usPerStep": round(cost["usPerStep"], 1), "plantUsPerStep": round(cost["plantUsPerStep"], 1),
                          "modelMs": round(1e3 * cost["modelS"])}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
