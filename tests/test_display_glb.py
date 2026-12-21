"""twin/display.py (#488): the display GLB is the render model with each part simplified by hw-console's simplifier (the function the pages
ran at load), its normals float32 and nothing interleaved; its record's input and terms are what assets/assetsfresh.py display_check judges."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
from types import SimpleNamespace
from typing import cast

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeSphere

from core import paths
from assets import assetsfresh
from twin import display, displayterms, glb
from twin.step_parts import Part

SELECTED_BY = ("twin/display.py", "twin/display.mjs", "twin/displayterms.py", "twin/glb.py")
PIN = (
    1,
    "5bba68eece61e7b747befc08c775f003c96efa0fd80ac63090b8ca030c25e535",
)  # (displayterms.VERSION, sha256 of twin/display.mjs): VERSION 1 as decided 12-11; re-pinned 12-11 for a comment-only edit (bake output byte-identical, shasum of the 0.003 bake f636e69f99c7d789)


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


def test_the_display_model_keeps_every_part_and_drops_triangles(assets, monkeypatch):
    """At the real bound (0.003) a 2 k-triangle sphere is already within it and keeps every triangle (probe 12-11: 2004 -> 2004; 0.01 gives
    1614, 0.05 gives 218). So the reduction is shown at 0.05; the real model's reduction is measured on the real model (779 988 triangles)."""
    path, _ = assets
    monkeypatch.setattr(displayterms, "ERROR", 0.05)
    stats = display.bake(path)
    src, dst = _gltf(path / "model.glb"), _gltf(path / "model_display.glb")

    def names(g):
        return sorted(n["name"] for n in g["nodes"] if "mesh" in n)

    assert names(dst) == names(src) == ["ball#0", "frame-box#1"]
    assert 0 < stats["triangles_after"] < stats["triangles_before"]


def test_at_the_real_bound_the_display_model_never_adds_triangles(assets):
    _, stats = assets
    assert 0 < stats["triangles_after"] <= stats["triangles_before"]


def test_normals_are_float_and_nothing_is_interleaved(assets):
    """A page gets plain float normals: simplify.js passes an interleaved int8 normal through unsimplified (the quantized render GLB)."""
    path, _ = assets
    dst = _gltf(path / "model_display.glb")
    for mesh in dst["meshes"]:
        prim = mesh["primitives"][0]
        normal = dst["accessors"][prim["attributes"]["NORMAL"]]
        assert normal["componentType"] == 5126 and not normal.get("normalized"), normal
    assert all("byteStride" not in v for v in dst["bufferViews"])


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
    monkeypatch.setattr(displayterms, "ERROR", 0.01)
    with pytest.raises(RuntimeError, match="term error"):
        assetsfresh.display_check(path)


def test_a_display_model_with_no_record_is_refused(assets):
    path, _ = assets
    (path / "provenance.json").unlink()
    with pytest.raises(RuntimeError, match="no provenance record: run `npm run display`"):
        assetsfresh.display_check(path)


def test_the_page_library_is_the_one_the_bake_loads():
    """The bake and the page's CDN file are one version (meshoptimizer 1.3.0): package.json pins it exactly."""
    pinned = json.loads((paths.ROOT / "package.json").read_text())["devDependencies"]["meshoptimizer"]
    assert displayterms.SIMPLIFIER == f"meshoptimizer@{pinned}"


def test_the_bake_code_is_pinned():
    """The bake's output is its code (twin/display.mjs): an edit there changes the output, so it bumps displayterms.VERSION, then re-pins here."""
    got = (displayterms.VERSION, hashlib.sha256((paths.ROOT / "twin" / "display.mjs").read_bytes()).hexdigest())
    assert got == PIN, f"twin/display.mjs changed: bump VERSION (twin/displayterms.py) and pin {got} as PIN here"
