"""STEP assembly -> flat list of located solids with stable ids.

Reads the OCAF document directly (not build123d.import_step) because
Shapr3D attaches its colors to each solid (sub-shape style), which the
generic importer drops, and because we want the original Unicode names.

Each solid is one renderable/classifiable unit. The id encodes the
child-index path through the assembly tree (instances of the same product
share a label, so labels alone are not unique) plus the solid index.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from build123d import Solid
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_Color
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPConstruct import STEPConstruct
from OCP.StepRepr import StepRepr_RepresentationItem
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import (XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_ColorTool,
                         XCAFDoc_DocumentTool, XCAFDoc_ShapeTool)
from OCP.collections import Sequence_TDF_Label

SOLID_RE = re.compile(r"#(\d+)=MANIFOLD_SOLID_BREP\(")
RGB = tuple[float, float, float]  # linear RGB, as OCCT stores it
# Exporters write the bare B-rep type when a body has no name.
GENERIC_NAMES = {"COMPOUND", "SOLID", "SHELL", "COMPSOLID"}


@dataclass(frozen=True, eq=False)  # identity hash: dict keys
class Part:
    idx: tuple[int, ...]  # child indices below the root
    path: tuple[str, ...]  # original label names along the tree ("" = unnamed)
    solid: Solid  # already in world coordinates (mm)
    color: RGB | None  # the solid's own CAD color
    j: int = 0  # solid index inside the leaf shape
    body: str = ""  # the solid's own name in the CAD (Shapr3D body name)
    ns: str = ""  # source namespace: "" = main STEP, else an accessory file

    @property
    def id(self) -> str:  # e.g. "0-3-1#2", "cam-0-0#5"; '-' and '#' survive GLTFLoader
        return "-".join(([self.ns] if self.ns else []) + list(map(str, self.idx))) + f"#{self.j}"


def _name(label: TDF_Label) -> str:
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        s = attr.Get().ToExtString()
        # OCAF placeholder or bare type name = unnamed
        return "" if s.startswith("=>[") or s in GENERIC_NAMES else s
    return ""


def _referred(label: TDF_Label) -> TDF_Label:
    ref = TDF_Label()
    return ref if XCAFDoc_ShapeTool.GetReferredShape_s(label, ref) else label


def _solid_names(step: Path, reader: STEPCAFControl_Reader) -> list:
    """(shape, name) for every named MANIFOLD_SOLID_BREP — Shapr3D's body
    names. OCAF keeps no per-solid names, so look each entity up in the
    reader's transfer map (ids come from the file text: scanning 300k model
    entities in Python is ~80 s, this is instant)."""
    ws = reader.ChangeReader().WS()
    model, tp = ws.Model(), ws.TransferReader().TransientProcess()
    ids = sorted(int(m) for m in SOLID_RE.findall(step.read_text("latin-1")))
    out, num = [], 0
    for ident in ids:
        num = model.NextNumberForLabel(f"#{ident}", num)
        ent = model.Value(num)
        assert isinstance(ent, StepRepr_RepresentationItem)  # (a named solid's entity: the transfer's polymorphic type)
        name = ent.Name().ToCString()
        shape = STEPConstruct.FindShape_s(tp, ent)
        if name and not shape.IsNull():
            out.append((shape, name))
    return out


def _color(colors: XCAFDoc_ColorTool, shape=None, label=None) -> RGB | None:
    c = Quantity_Color()
    for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
        if (shape is not None and colors.GetColor(shape, kind, c)) or \
           (label is not None and XCAFDoc_ColorTool.GetColor_s(label, kind, c)):
            return (round(c.Red(), 4), round(c.Green(), 4), round(c.Blue(), 4))
    return None


def load_parts(step: Path, ns: str = "") -> list[Part]:
    doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    if reader.ReadFile(str(step)) != IFSelect_RetDone or not reader.Transfer(doc):
        raise ValueError(f"cannot read STEP {step}")
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    named = _solid_names(step, reader)
    out: list[Part] = []

    def walk(label, loc: TopLoc_Location, idx, path, inherited) -> None:
        ref = _referred(label) if XCAFDoc_ShapeTool.IsReference_s(label) else label
        if ref is not label:
            loc = loc.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
        color = _color(colors, label=label) or _color(colors, label=ref) or inherited
        if XCAFDoc_ShapeTool.IsAssembly_s(ref):
            kids = Sequence_TDF_Label()
            XCAFDoc_ShapeTool.GetComponents_s(ref, kids)
            for i in range(kids.Length()):
                k = kids.Value(i + 1)
                walk(k, loc, idx + (i,), path + (_name(k) or _name(_referred(k)),), color)
            return
        exp = TopExp_Explorer(XCAFDoc_ShapeTool.GetShape_s(ref), TopAbs_SOLID)
        j = 0
        while exp.More():
            s = exp.Current()
            body = next((n for shp, n in named if shp.IsPartner(s)), "")
            out.append(Part(idx, path, Solid(TopoDS.Solid(s.Moved(loc))),
                            _color(colors, shape=s) or color, j, body, ns))
            exp.Next()
            j += 1

    roots = Sequence_TDF_Label()
    shapes.GetFreeShapes(roots)
    if roots.Length() != 1:  # ids are paths below a single root
        raise ValueError(f"expected one root assembly, found {roots.Length()}")
    walk(roots.Value(1), TopLoc_Location(), (), (), None)
    if not out:
        raise ValueError(f"no solids in {step}")
    return out
