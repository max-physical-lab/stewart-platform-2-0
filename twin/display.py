"""CLI: the model GLB in web/assets -> the display GLB and its preview in web/assets (#488), the interactive pages' draw model. The maker
is hw-console's (hwc.display: every machine's); this gives it this machine's bounds (twin/displayterms.py) and writes the record:
the input (model GLB's content) and the terms. source/assetsfresh.py display_check refuses the files when either changed, so a
stale display model is never served.

    uv run python -m twin.display [assets dir]     # npm run display; `npm run assets` runs it after the build
"""

from __future__ import annotations

import sys
from pathlib import Path

from hwc import display as maker

from core.paths import ASSETS
from source import provenance

from . import displayterms

PRODUCT = "model_display.glb"
PREVIEW = "model_preview.glb"  # drawn while PRODUCT downloads (hwc/web/shared/boot.js)


def bake(assets: Path = ASSETS) -> list[dict]:
    """The two GLBs beside `assets`'s model GLB, recorded in its provenance; the maker's counts (triangles, bytes)."""
    src = assets / "model.glb"
    if not src.is_file():
        raise RuntimeError(f"no {assets.name}/model.glb: run `npm run build`")
    stats = maker.bake(
        src, assets / PRODUCT, assets / PREVIEW, error_mm=displayterms.ERROR_MM, preview_mm=displayterms.PREVIEW_MM
    )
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
    for made in bake(Path(argv[0]) if argv else ASSETS):
        print(
            f"{Path(made['file']).name}: {made['triangles_before']:.0f} -> {made['triangles_after']:.0f} triangles, {made['bytes']} bytes"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
