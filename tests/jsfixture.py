"""The JS references, frozen: what the JS twin (deleted in f116335d and ce37fe91: its collide, motion,
sim and design modules) answered on the parity tests' cases, recorded
once while it existed (its recorder was deleted with it: see git history)
into tests/fixtures/js/<name>.json.

What is left are the fixtures keyed only on inputs that cannot move: the servo the JS ran on
(servo_frozen.json, never the drive's fit in use (hwc/motor/emu/servo.json)) and the cases the tests make themselves.
The ones keyed on the built assets (meshes, catalog, rig, joint tables, materials) were retired when
those moved on: the JS that could answer for the new ones is deleted, a re-recording is impossible,
and a fixture nobody can regenerate is dead weight (git history keeps them: ce37fe91 deleted the JS).
`load` fails when its key differs from the recording, naming what changed: restore the input, or
retire the test.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "js"
SERVO_FROZEN = FIXTURES / "servo_frozen.json"  # the servo JSON the JS ran on: params, fixed


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def _doc(x) -> str:
    return _sha(json.dumps(x, sort_keys=True, separators=(",", ":")).encode())


INPUTS = {
    "servo": lambda: _doc(
        json.loads(SERVO_FROZEN.read_text())["params"]
    )  # the frozen one: what the JS ran on, not the refit
}


def key(*names: str, **extra) -> dict:
    """{input: digest} for these inputs (extra: test-made inputs, digested as JSON)."""
    return {**{n: INPUTS[n]() for n in names}, **{n: _doc(v) for n, v in extra.items()}}


def load(name: str, *names: str, **extra):
    """The recorded JS answers for fixture `name`; a failure when the inputs it was recorded on
    (`names` from INPUTS, `extra` test-made) have changed: there is no JS to record again."""
    path = FIXTURES / f"{name}.json"
    doc = json.loads(path.read_text())
    now = key(*names, **extra)
    if set(now) != set(doc["key"]):
        raise ValueError(f"{path.name}: recorded on {sorted(doc['key'])}, asked for {sorted(now)}")
    changed = sorted(k for k in now if now[k] != doc["key"][k])
    if changed:
        pytest.fail(
            f"JS parity: {', '.join(changed)} changed since the JS was frozen at {doc['commit']} ({path.name}); "
            "the JS is deleted, so it cannot be recorded again: put the input back or retire the test",
            pytrace=False,
        )
    return doc["data"]


def js_meshes():
    """The JS decided clearances on the page's meshes (model GLB) at the margin
    itself: those meshes (space/scene.py MESHES), the slack (space/collide.py
    SLACK) off for the decisions, the signatures kept as the assets were built
    (space/limits.py slacked). A generator for a module-scoped fixture
    (tests/conftest.py js_meshes)."""
    from space import limits, limits_load, scene, terms

    built, swept = limits.slacked(), terms.limits_terms()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(terms, "SLACK", 0.0)
        m.setattr(limits, "slacked", lambda assets=None: built)  # (the built assets' key, whichever directory asks)
        m.setattr(
            limits_load, "limits_terms", lambda: swept
        )  # the tables' provenance as they were swept (the check: space/limits_load.py)
        m.setattr(scene, "MESHES", "render")
        yield
