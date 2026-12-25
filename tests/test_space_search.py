"""SEARCH (space/space.py) is the motion space's code version: its signature hashes only the inputs, so a change to the code that decides
motion_space JSON went unseen twice (a7ebb50 loosened the mesh test, 23bbc4a changed the trees' NaN rule; SEARCH stayed). This pins SEARCH
with what the search answers on a sample: one extreme (axis x+, climbed from zero by the pipeline's own search) and the home base at z0 0,
rounded to 1e-9 and hashed. An edit that leaves them alone needs nothing here. One that moves them fails until it bumps SEARCH, runs
`npm run space` (and space.audit) and pins the new pair. The mutant below proves the pin sees a changed certification step: a coarser scan
(pipeline.SCAN 4 -> 40 mm) must move the digest. Not in the sample: the other extremes, and control/envelope.py (home.balance, written after)."""

SELECTED_BY = (
    "space/*.py",
    "source/*.py",
    "core/*.py",
    "kin/*.py",
    "twin/tessellation.py",
)  # space/pipeline.py's import closure

import hashlib
import json

import numpy as np
import pytest

from space.space import SEARCH

PIN_OUTPUT = (
    15,
    "4738eb3d167ae4b5",
)  # (SEARCH, sha256 (16 hex) of _sample()), measured on jobdesk (cloud cce86ee, 12-13, #832)


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items() if k != "ms"}  # ms is wall time, not output
    if isinstance(x, (list, tuple, np.ndarray)):
        return [_plain(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return round(float(x), 9)
    if isinstance(x, np.integer):
        return int(x)
    return x


def _digest(out) -> str:
    return hashlib.sha256(json.dumps(_plain(out), sort_keys=True).encode()).hexdigest()[:16]


def _sample() -> dict:
    """The space pipeline._init builds, through public names only, and the same
    computations as its extreme and its home base (pipeline._base: run(tilt(...)))."""
    from space import limits_load
    from space.collide import Collider
    from space.error import ERR
    from space.home import tilt
    from space.pipeline import extreme
    from space.scene import load_scene
    from space.space import Space, run

    scene = load_scene()
    sp = Space(scene.rig, Collider(scene), limits_load.from_assets(scene.rig, scene.catalog), err=ERR)
    return {"extreme": extreme(sp, "axis", 0, 1), "base": run(tilt(sp, sp.platform(), 0))}


@pytest.mark.timeout(
    600
)  # the 10-minute hard limit (#832): a run past it fails with its stack instead of holding the gate
def test_the_search_output_is_pinned():
    got = (SEARCH, _digest(_sample()))
    assert got == PIN_OUTPUT, (
        f"the search's output changed on the pinned sample: {PIN_OUTPUT} -> {got}. Bump SEARCH (space/space.py), run `npm run space`, "
        "then pin the new pair as PIN_OUTPUT in tests/test_space_search.py"
    )


@pytest.mark.timeout(600)
def test_a_changed_certification_step_moves_the_pin(monkeypatch):
    """Mutant (#832): the certification's scan step, broken from 4 mm to 40 mm, must change the sampled output: the pin would fail and the
    search would be remade, not reused."""
    monkeypatch.setattr("space.pipeline.SCAN", 40.0)
    assert _digest(_sample()) != PIN_OUTPUT[1]
