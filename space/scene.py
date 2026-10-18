"""The built twin (web/assets) for the motion space: every part's mesh in CAD
coordinates (model.glb, read directly: one node per part named by its id, no
node transforms), catalog.json and rig.json.

Meshes keep the float32 vertices the GLB stores (as three.js reads them),
in float64 for the arithmetic.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
_TYPES = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}
_SIZE = {"SCALAR": 1, "VEC3": 3}


@dataclass(frozen=True)
class Mesh:
    V: np.ndarray  # n×3 float64 (mm, CAD)
    F: np.ndarray  # m×3 int64 vertex indices


@dataclass(frozen=True)
class Scene:
    meshes: dict  # part id -> Mesh
    catalog: dict
    rig: dict
    rest: dict | None = None  # part id -> (R 3×3, t 3): a rigid move of its mesh into CAD (design variants)


def _accessor(gltf: dict, binary: memoryview, k: int) -> np.ndarray:
    a = gltf["accessors"][k]
    view = gltf["bufferViews"][a["bufferView"]]
    dtype, width = np.dtype(_TYPES[a["componentType"]]), _SIZE[a["type"]]
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = view.get("byteStride", dtype.itemsize * width)
    raw = np.frombuffer(binary, np.uint8, count=(a["count"] - 1) * stride + dtype.itemsize * width, offset=start)
    rows = np.lib.stride_tricks.as_strided(raw, (a["count"], dtype.itemsize * width), (stride, 1))
    return np.ascontiguousarray(rows).view(dtype).reshape(a["count"], width) if width > 1 else \
        np.ascontiguousarray(rows).view(dtype).ravel()


def load_glb(path: Path) -> dict:
    """part id -> Mesh, for every mesh node of a GLB written by twin/glb.py."""
    data = path.read_bytes()
    magic, _, _ = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:
        raise ValueError(f"{path}: not a GLB")
    n = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20:20 + n])
    binary = memoryview(data)[20 + n + 8:]
    out = {}
    for node in gltf["nodes"]:
        if "mesh" not in node:
            continue
        if any(k in node for k in ("matrix", "translation", "rotation", "scale")):
            raise ValueError(f"mesh {node['name']} has a node transform")  # CAD coordinates only
        prims = gltf["meshes"][node["mesh"]]["primitives"]
        if len(prims) != 1 or prims[0].get("mode", 4) != 4:
            raise ValueError(f"mesh {node['name']}: want one triangle primitive")
        V = _accessor(gltf, binary, prims[0]["attributes"]["POSITION"]).astype(np.float64)
        idx = prims[0].get("indices")
        F = (_accessor(gltf, binary, idx).astype(np.int64) if idx is not None else np.arange(len(V)))
        out[node["name"]] = Mesh(V, F.reshape(-1, 3))
    return out


def stamp(assets: Path = ASSETS) -> tuple:
    """The build products as they are now (each entry's name and mtime): any
    rebuild changes it, so a reader built from them knows it is stale (npm run
    build swaps in a new meshes/ directory, constrain/envelope/contacts replace
    files, limits/space/servo rewrite them in place: each a new mtime)."""
    if not assets.is_dir():
        return ()
    return tuple(sorted((e.name, e.stat().st_mtime_ns) for e in assets.iterdir()))


@lru_cache(maxsize=2)
def load_scene(assets: Path = ASSETS) -> Scene:
    read = lambda f: json.loads((assets / f).read_text())  # noqa: E731
    return Scene(load_glb(assets / "model.glb"), read("catalog.json"), read("rig.json"))
