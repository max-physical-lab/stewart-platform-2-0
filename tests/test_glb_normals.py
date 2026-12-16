"""twin/glb.py: the render GLB's normals are normalized int8 (KHR_mesh_quantization). Its positions and indices are the float
writer's exactly (space/ and the physics read them), and each decoded normal lies within 0.5 degrees of the float one."""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location

from twin import glb
from twin.step_parts import Part

SELECTED_BY = ("twin/glb.py",)  # the exporter and what it writes
ANGLE_DEG = 0.5  # the int8 normal's bound: 0.5/127 per component → 0.38 degrees measured on the model


def _parts() -> list[Part]:
    box = BRepPrimAPI_MakeBox(20.0, 10.0, 5.0).Shape()
    cyl = BRepPrimAPI_MakeCylinder(4.0, 12.0).Shape()
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(30.0, -7.0, 2.0))
    return [
        cast(
            Part, SimpleNamespace(id="frame-box#0", color=None, solid=SimpleNamespace(wrapped=box))
        ),  # the writer reads these three fields only
        cast(
            Part,
            SimpleNamespace(
                id="legs-cyl#1", color=(0.2, 0.4, 0.8), solid=SimpleNamespace(wrapped=cyl.Moved(TopLoc_Location(t)))
            ),
        ),
    ]


def _read(path):
    """An independent decoder: node name -> {POSITION, NORMAL, indices} as float64 arrays (an int8 normal ÷ 127)."""
    data = path.read_bytes()
    n = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + n])
    off = 20 + n
    blob = data[off + 8 : off + 8 + struct.unpack_from("<I", data, off)[0]]

    def elements(i):
        a = gltf["accessors"][i]
        v = gltf["bufferViews"][a["bufferView"]]
        dt = np.dtype({5120: "<i1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]])
        comps = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        stride = v.get("byteStride", comps * dt.itemsize)
        x = np.ndarray(
            (a["count"], comps),
            dt,
            buffer=blob,
            offset=v.get("byteOffset", 0) + a.get("byteOffset", 0),
            strides=(stride, dt.itemsize),
        )
        x = x.astype(np.float64)
        return x / 127 if a.get("normalized") else x

    out = {}
    for node in gltf["nodes"]:
        if "mesh" not in node:  # the assembly root
            continue
        prim = gltf["meshes"][node["mesh"]]["primitives"][0]
        out[node["name"]] = {
            "POSITION": elements(prim["attributes"]["POSITION"]),
            "NORMAL": elements(prim["attributes"]["NORMAL"]),
            "indices": elements(prim["indices"]).ravel(),
        }
    return gltf, out


@pytest.fixture
def pair(tmp_path, monkeypatch):
    parts = _parts()
    float_path = tmp_path / "float.glb"
    monkeypatch.setattr(glb, "quantize_normals", lambda path: None)  # the writer's own output
    glb.write_glb(parts, float_path)
    monkeypatch.undo()
    quant_path = tmp_path / "quant.glb"
    glb.write_glb(parts, quant_path)  # parts already meshed: the second mesh call is a no-op
    return _read(float_path), _read(quant_path), quant_path


def test_positions_and_indices_are_the_float_writers_exactly(pair):
    (_, float_mesh), (_, quant_mesh), _ = pair
    assert sorted(float_mesh) == sorted(quant_mesh) == ["frame-box#0", "legs-cyl#1"]
    for name in float_mesh:
        assert np.array_equal(float_mesh[name]["POSITION"], quant_mesh[name]["POSITION"]), name
        assert np.array_equal(float_mesh[name]["indices"], quant_mesh[name]["indices"]), name


def test_normals_are_int8_and_within_half_a_degree(pair):
    (_, float_mesh), (gltf, quant_mesh), path = pair
    assert "KHR_mesh_quantization" in gltf["extensionsRequired"]
    for name in float_mesh:
        f, q = float_mesh[name]["NORMAL"], quant_mesh[name]["NORMAL"]
        assert f.shape == q.shape, name
        length = np.linalg.norm(q, axis=1)
        assert np.abs(length - 1).max() < 0.01, (
            name
        )  # the decoded normal stays unit: the int8 rounding moves it by ≤ 0.007
        unit = q / length[:, None]
        cos = np.clip(np.sum(f * unit, axis=1), -1.0, 1.0)
        assert np.degrees(np.arccos(cos.min())) < ANGLE_DEG, name
    accessor = gltf["accessors"][gltf["meshes"][0]["primitives"][0]["attributes"]["NORMAL"]]
    assert accessor["componentType"] == 5120 and accessor["normalized"] is True
    assert path.stat().st_size < (path.parent / "float.glb").stat().st_size  # the render is smaller
