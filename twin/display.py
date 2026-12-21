"""CLI: the model GLB in web/assets -> the display GLB in web/assets (#488): the render model with each part simplified within displayterms.ERROR of
its extent, the interactive pages' draw model. twin/display.mjs does the simplification (hw-console's own simplifier, the one the pages ran
at load); this writes its record: the input (model GLB's content) and the terms (twin/displayterms.py). assets/assetsfresh.py display_check
refuses the file when either changed, so a stale display model is never served.

    uv run python -m twin.display [assets dir]     # npm run display; `npm run assets` runs it after the build
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from core.paths import ASSETS
from source import provenance

from . import displayterms

HERE = Path(__file__).resolve().parent
BAKE = HERE / "display.mjs"
PRODUCT = "model_display.glb"


def bake(assets: Path = ASSETS) -> dict:
    """display GLB beside `assets`'s model GLB, recorded in its provenance; the bake's own counts (triangles, ms, bytes)."""
    src = assets / "model.glb"
    if not src.is_file():
        raise RuntimeError(f"no {assets.name}/model.glb: run `npm run build`")
    cmd = ["node", str(BAKE), str(src), str(assets / PRODUCT), repr(displayterms.ERROR), str(displayterms.SIMPLIFY_JS)]
    run = subprocess.run(cmd, cwd=provenance.ROOT, capture_output=True, text=True, check=False)
    if run.returncode:
        raise RuntimeError(f"display bake failed (node {BAKE.name}): {run.stderr.strip()[-2000:]}")
    stats = json.loads(run.stdout.strip().splitlines()[-1])
    provenance.record(
        PRODUCT,
        "twin.display",
        "npm run display",
        ["twin/display.py"],
        [src],
        displayterms.display_terms(),
        path=assets / "provenance.json",
    )
    return stats


def main(argv: list[str]) -> None:
    stats = bake(Path(argv[0]) if argv else ASSETS)
    print(
        f"{PRODUCT}: {stats['parts']} parts, {stats['triangles_before']:.0f} -> {stats['triangles_after']:.0f} triangles, "
        f"{stats['bytes']} bytes, simplify {stats['simplify_ms']} ms"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
