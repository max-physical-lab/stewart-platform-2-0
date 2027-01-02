"""twin/display.py (#488): the display GLB and its preview are made from the render model by hw-console's maker (tested there); the
record's input and terms are what source/assetsfresh.py display_check judges."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
from types import SimpleNamespace
from typing import cast

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeSphere

from source import assetsfresh
from twin import display, displayterms, glb
from twin.step_parts import Part

SELECTED_BY = ("twin/display.py", "twin/displayterms.py", "twin/glb.py")


def _parts(radius: float = 20.0) -> list[Part]:
    sphere = BRepPrimAPI_MakeSphere(radius).Shape()  # many triangles: the simplifier has something to take
    box = BRepPrimAPI_MakeBox(10.0, 10.0, 10.0).Shape()  # 12 triangles: under the simplifier's floor, kept as it is
    return [
        cast(Part, SimpleNamespace(id="ball#0", color=(0.2, 0.4, 0.8), solid=SimpleNamespace(wrapped=sphere))),
        cast(Part, SimpleNamespace(id="frame-box#1", color=None, solid=SimpleNamespace(wrapped=box))),
    ]


def _gltf(path):
    data = path.read_bytes()
    n = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + n])


@pytest.fixture
def assets(tmp_path):
    assert shutil.which("node") is not None, (
        "node is not installed (the display bake runs it): install it (brew install node)"
    )
    glb.write_glb(_parts(), tmp_path / "model.glb")
    stats = display.bake(tmp_path)
    return tmp_path, stats


def test_both_models_keep_every_part_by_name(assets):
    path, stats = assets

    def names(g):
        return sorted(n["name"] for n in g["nodes"] if "mesh" in n)

    src = names(_gltf(path / "model.glb"))
    assert src == ["ball#0", "frame-box#1"]
    assert names(_gltf(path / "model_display.glb")) == names(_gltf(path / "model_preview.glb")) == src
    assert all(0 < made["triangles_after"] <= made["triangles_before"] for made in stats)


def test_the_bake_is_deterministic(assets, tmp_path):
    path, _ = assets
    again = tmp_path / "again"
    again.mkdir()
    shutil.copy(path / "model.glb", again / "model.glb")
    display.bake(again)
    assert (
        hashlib.sha256((path / "model_display.glb").read_bytes()).digest()
        == hashlib.sha256((again / "model_display.glb").read_bytes()).digest()
    )


def test_a_fresh_display_model_passes_and_a_changed_model_refuses_it(assets):
    path, _ = assets
    assetsfresh.display_check(path)
    glb.write_glb(
        _parts(radius=21.0), path / "model.glb"
    )  # the model was rebuilt: its display copy is what it was made from
    with pytest.raises(RuntimeError, match="model_display.glb is stale"):
        assetsfresh.display_check(path)


def test_changed_terms_refuse_the_display_model(assets, monkeypatch):
    path, _ = assets
    monkeypatch.setattr(displayterms, "ERROR_MM", 1.0)
    with pytest.raises(RuntimeError, match="term error_mm"):
        assetsfresh.display_check(path)


def test_a_display_model_with_no_record_is_refused(assets):
    path, _ = assets
    (path / "provenance.json").unlink()
    with pytest.raises(RuntimeError, match="no provenance record: run `npm run display`"):
        assetsfresh.display_check(path)


def test_a_missing_preview_is_refused(assets):
    path, _ = assets
    (path / "model_preview.glb").unlink()
    with pytest.raises(RuntimeError, match="no .*model_preview.glb"):
        assetsfresh.display_check(path)
