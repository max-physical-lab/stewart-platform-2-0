"""Record design/sim.mjs (web/sim's rigid model) on a few runs, for
tests/test_mech_rigid.py to hold mech/rigid.py to after the JS is gone.

    uv run python -m tests.rigid_fixture      (needs node and design/sim.mjs)

-> tests/fixtures/rigid_sim.json: the assets' fingerprint (the runs are only
comparable on the same twin: a rebuild skips the test until re-recorded) and
per case the JS's stats, q0, saturation and every EVERY-th log row.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "rigid_sim.json"
INPUTS = ["web/assets/rig.json", "web/assets/catalog.json", "web/assets/model.glb", "web/assets/servo.json",
          "web/assets/motion_space.json", "twin/materials.json"]
# (scenario[:options], design or None): the built twin with delays; a design variant
# with a push; the trapezoid F5 (acc > 0), a speed cap, J0 and fill on another variant
CASES = [("heave:rate=800,skew=1", None), ("push:rate=800", "115,16,20"),
         ("tilt:acc=240,speed=1500,J0=200,fill=0.7", "120,10,10,150")]
EVERY = 20  # log rows kept (every 20 ms)
KEYS = ("t", "target", "pose", "q", "qTarget", "qd", "motorTorque", "torqueRange", "load", "gravity",
        "velocityTorque")


def fingerprint() -> str:
    h = hashlib.sha256()
    for f in INPUTS:
        h.update(f.encode())
        h.update((ROOT / f).read_bytes())
    return h.hexdigest()[:16]


def _record(arg: str, design: str | None, out: Path) -> dict:
    cmd = ["node", str(ROOT / "design" / "sim.mjs"), "--out", str(out), arg]
    if design:
        cmd[2:2] = ["--design", design]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(cmd)}:\n{done.stderr}")
    name = json.loads(done.stdout.splitlines()[-1])["name"]
    js = json.loads((out / f"sim_{name}.json").read_text())
    return {"arg": arg, "design": design, "file": name, "stats": js["stats"], "q0": js["q0"],
            "saturation": js["saturation"], "ratio": js["ratio"], "home": js["home"], "recorded": js["design"],
            "rows": len(js["log"]), "log": [{k: r[k] for k in KEYS} for r in js["log"][::EVERY]]}


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cases = [_record(arg, design, Path(tmp)) for arg, design in CASES]
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.write_text(json.dumps({"fingerprint": fingerprint(), "inputs": INPUTS, "every": EVERY, "cases": cases}))
    print(f"{FIXTURE.relative_to(ROOT)}: {len(cases)} cases, {FIXTURE.stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
