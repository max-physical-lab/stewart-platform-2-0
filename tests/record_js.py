"""Record the JS that the Python ports replace, for tests/frozen.py fixtures.

    uv run python -m tests.record_js [name …]   (needs node and the JS; default: all)

Each recorder runs the JS on the built twin exactly as its test used to and
writes tests/fixtures/<name>.json keyed on the inputs that run reads.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from tests.frozen import LIMITS, MATERIALS, RIG, ROOT, SERVO, TWIN, freeze

# mech/rigid.py (tests/test_mech_rigid.py): (scenario[:options], design or None): the built
# twin with delays; a design variant with a push; the trapezoid F5 (acc > 0), a speed cap,
# J0 and fill on another variant
RIGID_CASES = [("heave:rate=800,skew=1", None), ("push:rate=800", "115,16,20"),
               ("tilt:acc=240,speed=1500,J0=200,fill=0.7", "120,10,10,150")]
RIGID_EVERY = 20  # log rows kept (every 20 ms)
RIGID_KEYS = ("t", "target", "pose", "q", "qTarget", "qd", "motorTorque", "torqueRange", "load", "gravity",
              "velocityTorque")
INPUTS = {"js_rigid_sim": [RIG, SERVO, MATERIALS, TWIN], "js_mech_dyn": [RIG, MATERIALS, TWIN],
          "js_mech": [RIG, SERVO, MATERIALS, LIMITS, TWIN], "js_servo_trace": [SERVO],
          "js_fullmodel": [RIG, SERVO, MATERIALS, TWIN], "js_scenarios": []}
# tests/test_mech_dynamics.py: poses with crank rates (or none)
DYN_CASES = [[[0] * 6, None], [[15, -10, 12, 8, -5, 10], [1, -2, 0.5, 3, -1, 2]], [[0, 0, 20, 0, 0, 0], [2] * 6],
             [[10, 5, 0, -10, 12, -30], [-2, 1, 0, 2, 1, -1]]]
# tests/test_balance_parts.py: jumps (acc 0), a speed cap, trapezoids (acc > 0), on a shaft twice the rotor
SERVO_CMDS, SERVO_T, SERVO_LOAD = [[0, 3.0, 3000, 0], [0.05, -1.0, 600, 0], [0.1, 2.0, 3000, 120], [0.2, 0.5, 300, 30]], 0.3, 2.0
# tests/test_fullmodel.py (z 400: out of reach)
FULL_POSES = [[0, 0, 0, 0, 0, 0], [10, -5, 8, 4, -6, 9], [0, 0, -20, 0, 0, 0], [-15, 12, 5, -10, 8, -15], [0, 0, 400, 0, 0, 0]]
FULL_JS = """
import { readFileSync } from 'node:fs';
import { crankStiffness, fullModel, stiffnessEach } from './design/fullmodel.mjs';
import { mechModel } from './web/sim/params.js';
import { loadScene } from './design/scene.mjs';
const poses = JSON.parse(process.argv[1]), scene = await loadScene();
const servo = JSON.parse(readFileSync('web/assets/servo.json')).params;
const k = crankStiffness(mechModel(scene, scene.rig), servo);
console.log(JSON.stringify({ k, each: stiffnessEach(scene.rig, poses, k), full: fullModel(scene, scene.rig, servo, poses.slice(0, 4)) }));
"""
SCENARIOS_JS = """import { SCENARIOS } from './web/sim/scenarios.js';
const ts = Array.from({ length: 41 }, (_, i) => i / 40);
console.log(JSON.stringify(Object.fromEntries(Object.entries(SCENARIOS).map(([n, s]) =>
  [n, { label: s.label, duration: s.duration, poses: ts.map((u) => s.trajectory(u * s.duration)) }]))));"""


def _node(*args: str):
    out = subprocess.run(["node", *args], cwd=ROOT, capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"node {' '.join(args)[:200]}:\n{out.stderr}")
    return out.stdout


def _rigid(arg: str, design: str | None, out: Path) -> dict:
    cmd = ["design/sim.mjs", "--out", str(out), *(["--design", design] if design else []), arg]
    name = json.loads(_node(*cmd).splitlines()[-1])["name"]
    js = json.loads((out / f"sim_{name}.json").read_text())
    return {"arg": arg, "design": design, "file": name, "stats": js["stats"], "q0": js["q0"],
            "saturation": js["saturation"], "ratio": js["ratio"], "home": js["home"], "recorded": js["design"],
            "rows": len(js["log"]), "log": [{k: r[k] for k in RIGID_KEYS} for r in js["log"][::RIGID_EVERY]]}


def js_rigid_sim():
    with tempfile.TemporaryDirectory() as tmp:
        return {"every": RIGID_EVERY, "cases": [_rigid(a, d, Path(tmp)) for a, d in RIGID_CASES]}


def js_mech_dyn():
    run = lambda **k: json.loads(_node("tests/mech_dyn.mjs", json.dumps(k)))  # noqa: E731
    return {"cases": DYN_CASES, "js": run(cases=DYN_CASES), "assumed": run(cases=[], J0=200, fill=0.3)["mech"]}


def js_mech():
    return json.loads(_node("design/mech.mjs", "--stdout"))


def js_servo_trace():
    alpha = json.loads(_node("tests/servo_trace.mjs", SERVO, json.dumps(SERVO_CMDS), str(SERVO_T), str(SERVO_LOAD)))
    return {"cmds": SERVO_CMDS, "T": SERVO_T, "load": SERVO_LOAD, "alpha": alpha["alpha"]}


def js_fullmodel():
    return {"poses": FULL_POSES, **json.loads(_node("--input-type=module", "-e", FULL_JS, json.dumps(FULL_POSES)))}


def js_scenarios():
    return json.loads(_node("--input-type=module", "-e", SCENARIOS_JS))


def main(names: list[str]) -> None:
    for name in names or list(INPUTS):
        path = freeze(name, INPUTS[name], globals()[name]())
        print(f"{path.relative_to(ROOT)}: {path.stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main(sys.argv[1:])
