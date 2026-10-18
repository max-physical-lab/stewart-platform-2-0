"""JS outputs frozen for the Python ports to be held to after the JS is gone
(tests/fixtures/js_*.json, recorded by tests/record_js.py while it existed).

A fixture is only comparable on the inputs it was computed from: each one
carries the fingerprint of exactly what its run read, decoded (JSON files
parsed, so a reformat does not count; TWIN = every part's mesh and its
catalog id, name and finish: model.glb's bytes may change without the
geometry), and a test on it skips, saying why, when they change.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
TWIN = "twin"  # the built twin's meshes + catalog ids/names/finishes (web/assets/model.glb, catalog.json)
RIG, SERVO, MATERIALS = "web/assets/rig.json", "web/assets/servo.json", "twin/materials.json"
LIMITS = "web/assets/joint_limits.json"


def fingerprint(inputs: list[str]) -> str:
    h = hashlib.sha256()
    for f in inputs:
        if f == TWIN:
            from space.scene import load_scene

            s = load_scene()
            for i in sorted(s.meshes):
                m = s.meshes[i]
                h.update(i.encode())
                h.update(np.ascontiguousarray(m.V, np.float64).tobytes())
                h.update(np.ascontiguousarray(m.F, np.int64).tobytes())
            h.update(json.dumps(sorted((p["id"], p["name"], p["finish"]) for p in s.catalog["parts"])).encode())
        else:
            h.update(f.encode())
            h.update(json.dumps(json.loads((ROOT / f).read_text()), sort_keys=True).encode())
    return h.hexdigest()[:16]


def freeze(name: str, inputs: list[str], data) -> Path:
    path = FIXTURES / f"{name}.json"
    FIXTURES.mkdir(exist_ok=True)
    path.write_text(json.dumps({"fingerprint": fingerprint(inputs), "inputs": inputs, "data": data}))
    return path


def frozen(name: str, inputs: list[str]):
    """The fixture's data, or skip: its inputs changed since it was recorded."""
    path = FIXTURES / f"{name}.json"
    rec = json.loads(path.read_text())
    if rec["inputs"] != inputs:
        raise AssertionError(f"{path.name} was recorded on {rec['inputs']}, the test reads {inputs}")
    now = fingerprint(inputs)
    if rec["fingerprint"] != now:
        pytest.skip(f"{path.name}: {', '.join(inputs)} changed since the JS output was recorded "
                    f"({rec['fingerprint']} vs {now}); the JS is gone, so check the port by its own tests "
                    "(the physics checks) and drop or re-derive this case")
    return rec["data"]
