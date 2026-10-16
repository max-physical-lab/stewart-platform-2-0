"""CLI: STEP -> web/assets/{model.glb, inventory.json, rig.json}.

    uv run python -m twin.build [cad/simplified.step]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from .glb import write_glb
from .rig import build_rig
from .step_parts import Part, load_parts

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "web" / "assets"
DEFAULT_STEP = ROOT / "cad" / "simplified.step"


def describe(p: Part) -> dict:
    bb = p.solid.bounding_box()
    c = p.solid.center()
    return {
        "id": p.id,
        "path": list(p.path),
        "volume": round(p.solid.volume, 1),
        "centroid": [round(c.X, 2), round(c.Y, 2), round(c.Z, 2)],
        "bbox": [[round(bb.min.X, 2), round(bb.min.Y, 2), round(bb.min.Z, 2)],
                 [round(bb.max.X, 2), round(bb.max.Y, 2), round(bb.max.Z, 2)]],
    }


def main(argv: list[str]) -> None:
    step = Path(argv[0]) if argv else DEFAULT_STEP
    t0 = time.time()
    parts = load_parts(step)
    write_glb(parts, ASSETS / "model.glb")
    inv = {"source": step.name, "parts": [describe(p) for p in parts]}
    (ASSETS / "inventory.json").write_text(
        json.dumps(inv, ensure_ascii=False, indent=1))
    rig = build_rig(parts)
    (ASSETS / "rig.json").write_text(json.dumps(rig, ensure_ascii=False, indent=1))
    print(f"{len(parts)} solids -> {ASSETS}, {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
