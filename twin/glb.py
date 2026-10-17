"""Mesh parts and write one GLB with one named node per part.

Meshing (BRepMesh) and glTF writing (RWGltf_CafWriter) both run in OCCT's
C++; a pure-Python tessellation loop was minutes slower on the motor screws.
Units stay mm, axes stay STEP's Z-up (no converter); the viewer sets
camera.up = Z. Node name == Part.id so the viewer can address every solid.
"""

from __future__ import annotations

from pathlib import Path

from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Message import Message_ProgressRange
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.RWGltf import RWGltf_CafWriter
from OCP.RWMesh import RWMesh_NameFormat_Instance
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.collections import IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as StrMap
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_DocumentTool

from .step_parts import Part

GREY = (0.7, 0.7, 0.72)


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
        colors.SetColor(label, Quantity_Color(*(p.color or GREY), Quantity_TOC_RGB),
                        XCAFDoc_ColorGen)
    shapes.UpdateAssemblies()
    return doc


CHORD = 0.1  # mm: the tessellation's absolute chord error (relative=False)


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
    ok = writer.Perform(_doc(parts), StrMap(),
                        Message_ProgressRange())
    if not ok:
        raise RuntimeError(f"glTF export failed: {out}")
