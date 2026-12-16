"""Mesh parts and write one GLB with one named node per part.

Meshing (BRepMesh) and glTF writing (RWGltf_CafWriter) both run in OCCT's
C++; a pure-Python tessellation loop was minutes slower on the motor screws.
Units stay mm, axes stay STEP's Z-up (no converter); the viewer sets
camera.up = Z. Node name == Part.id so the viewer can address every solid.

The render's normals are stored as normalized int8 (KHR_mesh_quantization, 4-byte
stride): 4 bytes per vertex instead of 12, -9.4 MB of the 37 MB model. The error is
at most 0.5/127 per component (0.38 degrees measured). Positions and indices stay
exact: space/ and the physics read them, and the collision meshes never pass here.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.collections import (
    IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as StrMap,
)
from OCP.Message import Message_ProgressRange
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.RWGltf import RWGltf_CafWriter
from OCP.RWMesh import RWMesh_NameFormat_Instance
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool

from .step_parts import Part
from .tessellation import CHORD

GREY = (0.7, 0.7, 0.72)
GLB_MAGIC, GLB_VERSION = 0x46546C67, 2
QUANT = "KHR_mesh_quantization"  # the normals are normalized int8: a reader without it would take them as floats
COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
DTYPES = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}


def _doc(parts: list[Part]) -> TDocStd_Document:
    doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    root = shapes.NewShape()  # one assembly; each part is a named instance
    for p in parts:
        # Instances of one product share a TShape, so the product label is
        # shared too; the id must live on the per-instance component label.
        label = shapes.AddComponent(root, p.solid.wrapped, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(p.id))
        colors.SetColor(label, Quantity_Color(*(p.color or GREY), Quantity_TOC_RGB), XCAFDoc_ColorGen)
    shapes.UpdateAssemblies()
    return doc


def mesh(parts: list[Part], tol: float = CHORD, ang: float = 0.35) -> None:
    """Triangulate in place (kept on the shape; a second call is a no-op)."""
    for p in parts:
        # relative=False: absolute chord error; parallel per face.
        BRepMesh_IncrementalMesh(p.solid.wrapped, tol, False, ang, True)


def write_glb(parts: list[Part], out: Path) -> None:
    mesh(parts)
    out.parent.mkdir(parents=True, exist_ok=True)
    writer = RWGltf_CafWriter(TCollection_AsciiString(str(out)), True)
    writer.SetMergeFaces(True)  # one glTF mesh per part, not per B-rep face
    writer.SetNodeNameFormat(RWMesh_NameFormat_Instance)
    writer.SetMeshNameFormat(RWMesh_NameFormat_Instance)
    ok = writer.Perform(_doc(parts), StrMap(), Message_ProgressRange())
    if not ok:
        raise RuntimeError(f"glTF export failed: {out}")
    quantize_normals(out)


def _split(data: bytes) -> tuple[dict[str, Any], bytes]:
    """A GLB 2.0's JSON and BIN chunks."""
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC or version != GLB_VERSION or length != len(data):
        raise ValueError("not a GLB 2.0 file")
    n, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON":
        raise ValueError("GLB's first chunk is not JSON")
    off = 20 + n
    n2, kind2 = struct.unpack_from("<I4s", data, off)
    if kind2 != b"BIN\x00":
        raise ValueError("GLB has no BIN chunk")
    return json.loads(data[20 : 20 + n]), data[off + 8 : off + 8 + n2]


def _elements(gltf: dict[str, Any], blob: bytes, acc: dict[str, Any]) -> np.ndarray:
    """An accessor's elements as a (count, components) view of the BIN chunk."""
    view = gltf["bufferViews"][acc["bufferView"]]
    comps = COMPONENTS[acc["type"]]
    dt = np.dtype("<" + DTYPES[acc["componentType"]])
    stride = view.get("byteStride", comps * dt.itemsize)
    return np.ndarray(
        (acc["count"], comps),
        dt,
        buffer=blob,
        offset=view.get("byteOffset", 0) + acc.get("byteOffset", 0),
        strides=(stride, dt.itemsize),
    )


def quantize_normals(path: Path) -> None:
    """Rewrite every NORMAL accessor as normalized int8 (x/127, 4-byte stride); every other accessor is copied
    byte-for-byte. One bufferView per accessor, in order, so accessor i keeps index i."""
    gltf, blob = _split(path.read_bytes())
    normal: set[int] = {
        p["attributes"]["NORMAL"] for m in gltf["meshes"] for p in m["primitives"] if "NORMAL" in p["attributes"]
    }
    chunks: list[bytes] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    off = 0
    for i, acc in enumerate(gltf["accessors"]):
        arr = _elements(gltf, blob, acc)
        view = gltf["bufferViews"][acc["bufferView"]]
        new: dict[str, Any] = dict(acc, bufferView=i, byteOffset=0)
        if i in normal:
            if acc["componentType"] != 5126 or acc["type"] != "VEC3":
                raise ValueError(f"accessor {i}: a normal is VEC3 FLOAT")
            q = np.clip(np.rint(arr.astype(np.float64) * 127), -127, 127).astype(np.int8)
            raw = np.zeros((len(q), 4), np.int8)
            raw[:, :3] = q
            raw = raw.tobytes()
            stride = 4
            new.update(componentType=5120, normalized=True)
            new.pop("min", None)
            new.pop("max", None)
        else:
            raw = np.ascontiguousarray(arr).tobytes()
            stride = None
        pad = (-len(raw)) % 4
        bv: dict[str, Any] = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
        if stride:
            bv["byteStride"] = stride
        if "target" in view:
            bv["target"] = view["target"]
        views.append(bv)
        accessors.append(new)
        chunks.append(raw + b"\0" * pad)
        off += len(raw) + pad
    binary = b"".join(chunks)
    gltf.update(accessors=accessors, bufferViews=views, buffers=[{"byteLength": len(binary)}])
    gltf["extensionsUsed"] = sorted(set(gltf.get("extensionsUsed", [])) | {QUANT})
    # required: a reader without the extension would take the int8 normals as floats
    gltf["extensionsRequired"] = sorted(set(gltf.get("extensionsRequired", [])) | {QUANT})
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    total = 12 + 8 + len(js) + 8 + len(binary)
    path.write_bytes(
        struct.pack("<III", GLB_MAGIC, GLB_VERSION, total)
        + struct.pack("<I4s", len(js), b"JSON")
        + js
        + struct.pack("<I4s", len(binary), b"BIN\x00")
        + binary
    )
