"""The JS references, frozen: what the JS twin (web/collide, web/motion, web/sim,
design/*.mjs, design/method/*.mjs) answered on the parity tests' cases, recorded
once while it existed (tests/record_js.py, deleted with it: see git history)
into tests/fixtures/js/<name>.json.

Each fixture is keyed on the inputs its test reads, decoded (not the files'
bytes: a rebuild that writes the same meshes keeps it): the meshes as the GLB
stores them, the catalog fields the collider, the joint tables and the mass
model read, rig.json, joint_limits.json, the servo's parameters, the
materials (rig.json without its camera and note: no JS read them). Inputs that differ from the recording skip the test (the JS that
could answer for the new ones is gone); `load` names which, and the skip is loud (conftest skip_stale: the run's
summary lists it, SP2_STRICT_SKIPS fails the run). The servo is not one of them: the JS ran on servo_frozen.json, which the tests read
(`frozen_servo`), so a refit of web/assets/servo.json does not retire them.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "js"
SERVO_FROZEN = FIXTURES / "servo_frozen.json"  # the servo.json the JS ran on: params, fixed
PART_FIELDS = ("id", "name", "collide", "finish", "volume", "centroid", "bbox")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def _doc(x) -> str:
    return _sha(json.dumps(x, sort_keys=True, separators=(",", ":")).encode())


def _meshes(scene) -> str:
    h = hashlib.sha256()
    for pid in sorted(scene.meshes):
        m = scene.meshes[pid]
        h.update(pid.encode() + b"\0" + m.V.astype(np.float32).tobytes() + m.F.astype(np.int32).tobytes())
    return h.hexdigest()[:16]


def _catalog(scene) -> str:
    return _doc([{k: e[k] for k in PART_FIELDS if k in e} for e in scene.catalog["parts"]])


def _json(path: Path, part=None, drop=()):
    def read():
        x = json.loads(path.read_text())
        x = x if part is None else x[part]
        return _doc({k: v for k, v in x.items() if k not in drop})
    return read


def _limits_as_js() -> dict:
    """joint_limits.json as the JS read it: a partner signature that hashes the
    meshes' slack (space/limits.py slacked) — current for this assembly — is
    the slack-free one the JS wrote (its meshes had none); a stale one stays."""
    from space import limits  # noqa: PLC0415
    x, scene = json.loads((ASSETS / "joint_limits.json").read_text()), _loaded()
    p = x.get("partners")
    if p and limits.slacked() and p["signature"] == limits.partner_signature(scene.rig, scene.catalog):
        with pytest.MonkeyPatch.context() as m:
            m.setattr(limits, "slacked", lambda: [])
            x["partners"] = {**p, "signature": limits.partner_signature(scene.rig, scene.catalog)}
    return x


_scene = None


def _loaded():
    global _scene
    if _scene is None:
        from space.scene import load_scene
        _scene = load_scene(meshes="render")  # what the JS read, whatever MESHES a module runs at
    return _scene


def _materials() -> dict:
    from twin.materials import MATERIALS  # the one reader of twin/materials.json
    return {k: v for k, v in MATERIALS.items() if k != "doc"}  # the numbers, not the prose


INPUTS = {
    "meshes": lambda: _meshes(_loaded()),
    "catalog": lambda: _catalog(_loaded()),
    "rig": _json(ASSETS / "rig.json", drop=("camera", "note")),  # nothing the JS read (the camera is still open)
    "joint_limits": lambda: _doc(_limits_as_js()),
    "servo": _json(SERVO_FROZEN, "params"),  # the frozen one (`frozen_servo`): what the JS ran on, not the refit
    "servo_fixed": _json(SERVO_FROZEN, "fixed"),  # the bench J0 and ceilings (a run's J0 override)
    "materials": lambda: _doc(_materials()),
}


def key(*names: str, **extra) -> dict:
    """{input: digest} for these inputs (extra: test-made inputs, digested as JSON)."""
    return {**{n: INPUTS[n]() for n in names}, **{n: _doc(v) for n, v in extra.items()}}


def load(name: str, *names: str, **extra):
    """The recorded JS answers for fixture `name`, or a loud skip when the inputs it
    was recorded on (`names` from INPUTS, `extra` test-made) have changed."""
    path = FIXTURES / f"{name}.json"
    doc = json.loads(path.read_text())
    now = key(*names, **extra)
    if set(now) != set(doc["key"]):
        raise ValueError(f"{path.name}: recorded on {sorted(doc['key'])}, asked for {sorted(now)}")
    changed = sorted(k for k in now if now[k] != doc["key"][k])
    if changed:
        from tests.conftest import skip_stale  # noqa: PLC0415
        skip_stale(f"JS parity: {', '.join(changed)} changed since the JS was frozen at {doc['commit']} ({path.name})")
    return doc["data"]


def js_meshes():
    """The JS decided clearances on the page's meshes (model.glb) at the margin
    itself: those meshes (space/scene.py MESHES), the slack (space/collide.py
    SLACK) off for the decisions, the signatures kept as the assets were built
    (space/limits.py slacked). A generator for a module-scoped fixture
    (tests/conftest.py js_meshes)."""
    from space import collide, limits, scene  # noqa: PLC0415
    built, terms = limits.slacked(), limits.terms()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(collide, "SLACK", 0.0)
        m.setattr(limits, "slacked", lambda: built)
        m.setattr(limits, "terms", lambda: terms)  # the tables' provenance as they were swept
        m.setattr(scene, "MESHES", "render")
        yield


@contextlib.contextmanager
def frozen_servo():
    """The servo the JS ran on (servo_frozen.json) where the code under test reads it, for one test: balance.servo
    `load()`'s default path, the rotor inertia mech_model and rigidrun assume (mech/model.py ASSUMED: the refit moved
    J0 128 -> 129 g·cm² the other way), mech/mech.py's and design/study.py's `ASSETS / "servo.json"` (an assets
    directory of links to the real files, bar this one). Yields (params, fixed): `with jsfixture.frozen_servo():` in
    a module fixture, or conftest's `frozen_servo` for a test."""
    from balance import servo  # noqa: PLC0415
    from mech import mech, model, rigidrun  # noqa: PLC0415
    from space import scene  # noqa: PLC0415
    params, fixed = servo.load(SERVO_FROZEN)
    assumed = model.ASSUMED.with_(j0=fixed["j0"])
    assert model.mech_model.__defaults__ == (model.ASSUMED,), "mech_model(…, a=ASSUMED) is the one default"
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as m:
        assets = Path(tmp)
        for f in ASSETS.iterdir():
            if f.name != "servo.json":
                (assets / f.name).symlink_to(f)
        (assets / "servo.json").symlink_to(SERVO_FROZEN)
        m.setattr(servo.load, "__defaults__", (SERVO_FROZEN,))
        m.setattr(model.mech_model, "__defaults__", (assumed,))
        m.setattr(rigidrun, "ASSUMED", assumed)
        m.setattr(mech, "ASSETS", assets)
        m.setattr(scene, "ASSETS", assets)  # design/study.py _init imports it at its call
        yield params, fixed
