"""CLI: STEP -> web/assets/{model.glb, catalog.json, rig.json, stewart.xml, meshes/}.

    uv run python -m twin.build [cad/simplified.step]

Accessory STEPs (twin/model.py) are always added on top of the main one.

Everything is computed before anything is written, so a failing rule or
geometric check never leaves assets with mismatched ids behind. The MuJoCo
model is staged (meshes exported, compiled, home loops checked) first too.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from .catalog import build_catalog
from .glb import write_glb
from .mjcf import check, export_meshes, to_xml
from .model import DEFAULT_STEP, ROOT, load_model
from .rig import build_rig
from .step_parts import Part

ASSETS = ROOT / "web" / "assets"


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
    return {"id": p.id, **entry, "cad_path": list(p.path),
            "volume": round(p.solid.volume, 1),
            "centroid": [round(c.X, 2), round(c.Y, 2), round(c.Z, 2)],
            "bbox": [[round(v, 2) for v in (bb.min.X, bb.min.Y, bb.min.Z)],
                     [round(v, 2) for v in (bb.max.X, bb.max.Y, bb.max.Z)]]}


def _swap_in(stage: Path, dest: Path) -> None:
    """Move every staged output into dest by rename; a replaced directory is
    first renamed aside into the stage (deleted with it)."""
    for src in sorted(stage.iterdir()):
        target = dest / src.name
        if src.is_dir() and target.exists():
            os.replace(target, stage / f"{src.name}.old")
        os.replace(src, target)


def main(argv: list[str]) -> None:
    step = Path(argv[0]) if argv else DEFAULT_STEP
    t0 = time.time()
    parts = load_model(step)
    catalog = build_catalog(parts)
    rig = build_rig(parts, catalog)
    cat_json = {"source": step.name, "finishes": catalog["finishes"],
                "parts": sorted((describe(p, catalog["parts"][p.id]) for p in parts),
                                key=lambda e: e["name"])}
    xml, meshes = to_xml(parts, catalog, rig)
    ASSETS.mkdir(parents=True, exist_ok=True)
    # Stage next to ASSETS (same filesystem: os.replace is a rename), so the
    # old assets are only touched after every output exists and checks out.
    with tempfile.TemporaryDirectory(dir=ASSETS.parent, prefix=".assets-") as tmp:
        stage = Path(tmp)
        export_meshes(meshes, stage / "meshes")
        (stage / "stewart.xml").write_text(xml)
        check(stage / "stewart.xml")
        write_glb(parts, stage / "model.glb")
        (stage / "catalog.json").write_text(json.dumps(cat_json, ensure_ascii=False, indent=1))
        (stage / "rig.json").write_text(json.dumps(_plain(rig), indent=1))
        _swap_in(stage, ASSETS)
    (ASSETS / "inventory.json").unlink(missing_ok=True)  # superseded by catalog.json
    print(f"{len(parts)} solids -> {ASSETS}, {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
