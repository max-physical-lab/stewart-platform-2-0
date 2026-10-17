"""CLI: STEP -> web/assets/{model.glb, catalog.json, rig.json}.

    uv run python -m twin.build [cad/simplified.step]

With cad/plate_design.json present, the moving plate is replaced by the
designed one (twin/plate.py) and also written to cad/out/moving_plate.step
for import into Shapr3D, with its 1:1 cutting drawing moving_plate.pdf
(twin/drawing.py); its crank extension "e" (mm, needs the gearbox)
moves every crank chain out along its motor axis (twin/extension.py); with
cad/crank_hub.step present that extension is the redesigned hub's
(twin/hub.py), measured and checked against "e". With cad/full_gearbox.step present, every leg gets
the detailed belt gearbox (twin/drive.py) and rig.json its spec.

Everything is computed before anything is written, so a failing rule or
geometric check never leaves assets with mismatched ids behind.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
from build123d import export_step

from . import gearbox
from .catalog import build_catalog
from .drawing import PLATE_STEP, drawing, pdf, profile
from .drive import group_inertia, install
from .extension import extend, hub_radius
from .glb import write_glb
from .hub import load as load_hub
from .plate import design_plate, load_design, pair_centers
from .rig import build_rig
from .step_parts import Part, load_parts

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"
DEFAULT_STEP = ROOT / "cad" / "simplified.step"
PLATE_DESIGN = ROOT / "cad" / "plate_design.json"
PLATE_PDF = PLATE_STEP.with_suffix(".pdf")
GEARBOX_STEP = ROOT / "cad" / "full_gearbox.step"
CRANK_HUB_STEP = ROOT / "cad" / "crank_hub.step"


def _plain(x):
    """numpy -> JSON-ready at full precision: the rig carries rotations and
    joint points whose closure checks fail on rounded values."""
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, np.ndarray):
        return [_plain(v) for v in x.tolist()]
    if isinstance(x, (float, np.floating)):
        return float(x)
    return x


def describe(p: Part, entry: dict) -> dict:
    bb = p.solid.bounding_box()
    c = p.solid.center()
    return {"id": p.id, **entry, "cad_body": p.body, "cad_path": list(p.path),  # the part's own (a replaced hub)
            "volume": round(p.solid.volume, 1),
            "centroid": [round(c.X, 2), round(c.Y, 2), round(c.Z, 2)],
            "bbox": [[round(v, 2) for v in (bb.min.X, bb.min.Y, bb.min.Z)],
                     [round(v, 2) for v in (bb.max.X, bb.max.Y, bb.max.Z)]]}


def main(argv: list[str]) -> None:
    step = Path(argv[0]) if argv else DEFAULT_STEP
    t0 = time.time()
    parts = load_parts(step)
    design = load_design(PLATE_DESIGN)
    cad_catalog = build_catalog(parts)
    bolted = [g["plate_holes"] for g in build_rig(parts, cad_catalog)["legs"]]
    pairs = pair_centers(bolted)  # CAD plate's pair azimuths: fixed by the base symmetry
    if design:
        names = cad_catalog["parts"]
        if not any(e["name"] == "platform/moving_plate" for e in names.values()):
            raise ValueError("plate design given but the CAD has no platform/moving_plate")
        parts = [design_plate(p, design, bolted) if names[p.id]["name"] == "platform/moving_plate"
                 else p for p in parts]
    catalog = build_catalog(parts)
    gear = None
    if GEARBOX_STEP.exists():
        gparts, spec = gearbox.load(GEARBOX_STEP)
        parts = install(parts, catalog, gparts, spec)
        gear = {"source": GEARBOX_STEP.name, "ratio": spec["ratio"], "stages": [
            {k: v for k, v in s.items() if k != "teeth"} for s in spec["stages"]],
            "groups": group_inertia(gparts, spec)}
    if gear:
        gear["output_hub_r"] = hub_radius(catalog["legs"][0]["drive"]["supports"])
    e = design.get("e", 0) if design else 0
    hub = load_hub(CRANK_HUB_STEP) if CRANK_HUB_STEP.exists() else None
    if hub is not None and not design:
        raise ValueError(f"{CRANK_HUB_STEP.name} carries a crank extension: give its e in {PLATE_DESIGN.name}")
    if e or hub is not None:
        if gear is None:
            raise ValueError("a crank extension needs the gearbox (cad/full_gearbox.step)")
        parts = extend(parts, catalog, e, gear["output_hub_r"], hub)
    rig = build_rig(parts, catalog)
    plate = next(p for p in parts if catalog["parts"][p.id]["name"] == "platform/moving_plate")
    plate_profile = profile(plate.solid)  # also refuses a plate a cutting drawing cannot describe
    rig["platform"]["pairs"] = pairs
    rig["platform"]["radius"] = plate_profile["outline"][2]  # mm, the built disk (design studies: plateFor)
    rig["crank_extension"] = e  # mm, already in every leg (design studies extend from here)
    rig["crank_hub"] = CRANK_HUB_STEP.name if hub else None  # the extension is in this part, not a spacer
    if gear:
        rig["gearbox"] = gear
    cat_json = {"source": step.name, "finishes": catalog["finishes"],
                "parts": sorted((describe(p, catalog["parts"][p.id]) for p in parts),
                                key=lambda e: e["name"])}
    if design:  # before any asset is written: a failure here leaves nothing half-done
        PLATE_STEP.parent.mkdir(parents=True, exist_ok=True)
        tmp_step, tmp_pdf = PLATE_STEP.with_suffix(".step.tmp"), PLATE_PDF.with_suffix(".pdf.tmp")
        try:
            tmp_pdf.write_bytes(pdf(drawing(plate_profile)))
            if not export_step(plate.solid, str(tmp_step)):
                raise RuntimeError(f"STEP export failed: {tmp_step}")
            tmp_step.replace(PLATE_STEP)  # the cutting drawing and its STEP land together
            tmp_pdf.replace(PLATE_PDF)
        finally:
            tmp_step.unlink(missing_ok=True)
            tmp_pdf.unlink(missing_ok=True)
    else:  # no design: a plate STEP/drawing left from one would be stale
        PLATE_STEP.unlink(missing_ok=True)
        PLATE_PDF.unlink(missing_ok=True)
    write_glb(parts, ASSETS / "model.glb")
    (ASSETS / "catalog.json").write_text(json.dumps(cat_json, ensure_ascii=False, indent=1))
    (ASSETS / "rig.json").write_text(json.dumps(_plain(rig), indent=1))
    (ASSETS / "inventory.json").unlink(missing_ok=True)  # superseded by catalog.json
    print(f"{len(parts)} solids -> {ASSETS}, {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
