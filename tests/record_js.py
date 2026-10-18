"""Record the JS answers the parity tests compare against (tests/jsfixture.py),
once, while the JS exists: every node call those tests made, on their cases.

    uv run python -m tests.record_js [name …]      (needs node and the JS)
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from tests import jsfixture as F

ROOT = F.ROOT
SCENE = ("meshes", "catalog", "rig")
COMMIT = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                        check=True).stdout.strip()


def node(*args, stdin=None) -> str:
    out = subprocess.run(["node", *args], cwd=ROOT, input=stdin, capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"node {' '.join(map(str, args))[:200]}:\n{out.stderr}")
    return out.stdout


def ref(*args):
    return json.loads(node("tests/js_ref.mjs", *args))


def space():
    from tests.test_space_parity import POSES, REPORT, WALK
    F.save("space_kin", COMMIT, ref("kin", *WALK), "rig", walk=WALK)
    F.save("space_check", COMMIT, ref("check", *POSES), *SCENE, poses=POSES)
    F.save("space_check_limits", COMMIT, ref("checkl", "0.5", *POSES[1:]), *SCENE, "joint_limits", poses=POSES[1:],
           margin=0.5)
    srv = subprocess.Popen(["node", "design/space_server.mjs"], cwd=ROOT, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, text=True)
    def ask(**q):
        srv.stdin.write(json.dumps({"id": 1, **q}) + "\n")
        srv.stdin.flush()
        return json.loads(srv.stdout.readline())
    try:
        assert json.loads(srv.stdout.readline())["ready"]
        s = ask(op="open")["session"]
        walk = [{"report": ask(op="report", session=s, pose=p), "pose": ask(op="state", session=s)["pose"]}
                for p in REPORT]
    finally:
        srv.stdin.close()
        srv.wait(10)
    for w in walk:
        w["report"].pop("id")
    F.save("space_report", COMMIT, walk, *SCENE, "joint_limits", poses=REPORT)


def limits():
    from tests.test_space_limits import violation_cases
    F.save("limits_partners", COMMIT, ref("partners", "1.8", "1")[0], *SCENE, margin=1.8, leg=1)
    _, args = violation_cases()
    F.save("limits_violations", COMMIT, ref("viol", *args), "rig", "catalog", "joint_limits", cases=args)


def motion():
    from tests.test_space_motion import TARGETS
    F.save("space_walks", COMMIT, ref("seg", "--no-err", *TARGETS), *SCENE, "joint_limits", targets=TARGETS)
    F.save("space_slices", COMMIT, ref("slice", "--no-err", "3,1", "1,-1"), *SCENE, "joint_limits",
           slices=[[3, 1], [1, -1]])


def fullmodel():
    from tests.test_fullmodel import POSES
    js = """
import { readFileSync } from 'node:fs';
import { crankStiffness, fullModel, stiffnessEach } from './design/fullmodel.mjs';
import { mechModel } from './web/sim/params.js';
import { loadScene } from './design/scene.mjs';
const poses = JSON.parse(process.argv[1]), scene = await loadScene();
const servo = JSON.parse(readFileSync('web/assets/servo.json')).params;
const k = crankStiffness(mechModel(scene, scene.rig), servo);
console.log(JSON.stringify({ k, each: stiffnessEach(scene.rig, poses, k), full: fullModel(scene, scene.rig, servo, poses.slice(0, 4)) }));
"""
    data = json.loads(node("--input-type=module", "-e", js, json.dumps(POSES)))
    F.save("fullmodel", COMMIT, data, *SCENE, "servo", "materials", poses=POSES)


def method():
    from tests.test_method_parity import BUILT
    from tests.method_worlds import WORLDS
    F.save("method_worlds", COMMIT, json.loads(node("tests/method_worlds.mjs")), worlds=WORLDS)
    files = sorted((ROOT / "design" / "studies").glob("*.json"))
    script = ("import { loadSpec } from './design/method/spec.mjs';"
              f"const b = {json.dumps(BUILT)};"
              "for (const f of process.argv.slice(1)) console.log(loadSpec(f, b).hash);")
    hashes = node("--input-type=module", "-e", script, *map(str, files)).split()
    F.save("method_spec_hash", COMMIT, {f.name: {"spec": F._sha(f.read_bytes()), "hash": h} for f, h in zip(files, hashes)},
           built=BUILT)
    js = ("import fs from 'node:fs'; import { builtParams } from './design/method/ops.mjs';"
          "console.log(JSON.stringify(builtParams(JSON.parse(fs.readFileSync('web/assets/rig.json')))));")
    F.save("built_params", COMMIT, json.loads(node("--input-type=module", "-e", js)), "rig")
    writer = (ROOT / "design/method/json.mjs").as_uri()
    js = (f"import('{writer}').then((m) => process.stdout.write(m.stringify("
          "{ a: Infinity, b: [-Infinity, NaN, 1.5, [Infinity]], c: { d: null, e: 'r' } }, 1)))")
    F.save("method_json", COMMIT, node("-e", js))


def design():
    from design.ops import Ops
    from space.scene import load_scene
    from tests.test_design_parity import _cases
    cases = _cases(Ops(load_scene()).built)
    arg = json.dumps([{"mode": m, "design": d, **({"poses": p} if p else {})} for m, d, p in cases])
    F.save("design_variants", COMMIT, json.loads(node("tests/js_design.mjs", arg)), *SCENE, "joint_limits",
           cases=json.loads(arg))


def coverage():
    from design.variant import current_design
    from space.scene import load_scene
    from tests.test_coverage_parity import DIRS, REFINE, designs_of
    designs = designs_of(current_design(load_scene().rig)["e"])
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "designs.json"
        f.write_text(json.dumps(designs))
        name = f"record_js_{Path(tmp).name}"
        node("design/study.mjs", "--designs", str(f), "--workers", "1", "--dirs", str(DIRS), "--refine", str(REFINE), "--seed", "11",
             "--out", name)
        out = ROOT / "design" / "out" / f"{name}.json"
        data = json.loads(out.read_text())
        for g in out.parent.glob(f"{name}.json*"):
            g.unlink()
    F.save("coverage_study", COMMIT, data, *SCENE, "joint_limits", "servo", "materials", designs=designs,
           dirs=DIRS, refine=REFINE, seed=11)


def select():
    from tests.test_select_parity import write_studies
    with tempfile.TemporaryDirectory() as tmp:
        d = write_studies(Path(tmp))
        files = [str(d / "a.json"), str(d / "b.jsonl"), "--threshold", str(d / "t.json"), "--tie", "0.02"]
        stdout = node("design/select.mjs", *files, "--json", str(d / "js.json"))
        data = {"json": json.loads((d / "js.json").read_text()), "stdout": stdout.replace(str(d), "<dir>")}
        inputs = {f: (d / f).read_text() for f in ("a.json", "b.jsonl", "t.json")}
    F.save("select", COMMIT, data, studies=inputs)


def rigid_sim():
    from tests.test_mech_rigid import CASES, EVERY, KEYS
    cases = []
    with tempfile.TemporaryDirectory() as tmp:
        for arg, d in CASES:
            name = json.loads(node("design/sim.mjs", "--out", tmp, *(["--design", d] if d else []), arg).splitlines()[-1])["name"]
            js = json.loads((Path(tmp) / f"sim_{name}.json").read_text())
            cases.append({"arg": arg, "design": d, "file": name, "stats": js["stats"], "q0": js["q0"],
                          "saturation": js["saturation"], "ratio": js["ratio"], "home": js["home"],
                          "recorded": js["design"], "rows": len(js["log"]),
                          "log": [{k: r[k] for k in KEYS} for r in js["log"][::EVERY]]})
    F.save("rigid_sim", COMMIT, cases, *SCENE, "servo", "servo_fixed", "materials", cases=CASES, every=EVERY, keys=KEYS)


def mech_dyn():
    from tests.test_mech_dynamics import ASSUMED_CASE, CASES
    js = json.loads(node("tests/mech_dyn.mjs", json.dumps({"cases": CASES})))
    assumed = json.loads(node("tests/mech_dyn.mjs", json.dumps({"cases": [], **ASSUMED_CASE})))["mech"]
    F.save("mech_dyn", COMMIT, {"js": js, "assumed": assumed}, *SCENE, "materials", cases=CASES, assumed=ASSUMED_CASE)


def mech():
    F.save("mech", COMMIT, json.loads(node("design/mech.mjs", "--stdout")), *SCENE, "servo", "materials", "joint_limits")


def servo_trace():
    from tests.test_balance_parts import SERVO_CMDS, SERVO_LOAD, SERVO_T
    out = node("tests/servo_trace.mjs", "web/assets/servo.json", json.dumps(SERVO_CMDS), str(SERVO_T), str(SERVO_LOAD))
    F.save("servo_trace", COMMIT, json.loads(out)["alpha"], "servo", cmds=SERVO_CMDS, T=SERVO_T, load=SERVO_LOAD)


def scenarios():
    js = """import { SCENARIOS } from './web/sim/scenarios.js';
const ts = Array.from({ length: 41 }, (_, i) => i / 40);
console.log(JSON.stringify(Object.fromEntries(Object.entries(SCENARIOS).map(([n, s]) =>
  [n, { label: s.label, duration: s.duration, poses: ts.map((u) => s.trajectory(u * s.duration)) }]))));"""
    F.save("scenarios", COMMIT, json.loads(node("--input-type=module", "-e", js)), samples=41)


ALL = {f.__name__: f for f in (space, limits, motion, fullmodel, method, design, coverage, select,
                                rigid_sim, mech_dyn, mech, servo_trace, scenarios)}

if __name__ == "__main__":
    for name in sys.argv[1:] or ALL:
        ALL[name]()
        print(name, "recorded at", COMMIT)
