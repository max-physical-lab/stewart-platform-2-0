"""The page's scene is what it was before the viewer moved to hwc: the built model (model GLB, catalog JSON, rig JSON)
organised and drawn by this machine's page code in node, without a GPU, in the pose of each case (tests/fixtures/
scene_cases.json: five poses with the joints the host's IK gave) and as loaded; every node of the scene (name or, for a
batch, its parts; visibility; the 16 doubles of its matrix, byte for byte) is hashed (tests/scene_hash.mjs). The digests
in tests/fixtures/scene_hash.json were recorded on the code before the move (origin/main 25a84a75) and are the same
after it. They follow the built assets: a rebuild that changes the rig, the catalog's colours or the part ids moves
them, and then they are re-recorded (the cause reviewed): SP2_RECORD_SCENE=1 uv run pytest tests/test_web_scene.py."""

import json
import os
import subprocess

from hwc import serve

from tests.conftest import ROOT, _built

SELECTED_BY = ("hwc-dependency",)  # a new hwc pin reaches this (source/depchange.py)
DIGESTS = ROOT / "tests" / "fixtures" / "scene_hash.json"


def test_the_scene_is_matrix_for_matrix_what_it_was():
    assets = _built("rig.json").parent
    for f in ("catalog.json", "model.glb"):
        _built(f)
    out = subprocess.run(
        [
            "node",
            "--import",
            str(serve.WEB / "node-resolve.mjs"),
            str(ROOT / "tests" / "scene_hash.mjs"),
            str(assets),
            str(ROOT / "tests" / "fixtures" / "scene_cases.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    digests = json.loads(out.stdout)
    assert len(digests) == 6 and len(set(digests)) == 6, "the model as loaded, then five different poses"
    if os.environ.get("SP2_RECORD_SCENE"):
        DIGESTS.write_text(json.dumps(digests) + "\n")
    want = json.loads(DIGESTS.read_text())
    moved = [i for i, (a, b) in enumerate(zip(digests, want, strict=True)) if a != b]
    assert not moved, (
        f"the scene differs at case {moved} (0: as loaded, 1..5: the poses of tests/fixtures/scene_cases.json); rebuilt assets? see this file's docstring"
    )
