"""The display GLB's terms, its term in the provenance record (source/provenance.py "display GLB", twin/display.py).

the display GLB in web/assets is the render model (model GLB) simplified and packed by hw-console's maker (hwc.display): what the
interactive pages draw (#488). Its record holds the hash of model GLB it was made from (the input) and these terms: this machine's
bounds and the maker's code.

Imports nothing heavy: the real hub's judge reads it (source/assetsfresh.py display_check).
"""

from __future__ import annotations

from pathlib import Path

import hwc

from source import provenance

ERROR_MM = (
    0.15  # the display model's surface against the render model's: under a quarter pixel with the whole machine in view
)
PREVIEW_MM = 8.0  # the preview's: drawn for a second or two
MAKER = Path(hwc.__file__).parent / "display.mjs"  # the pinned hw-console's


def display_terms() -> dict:
    """The display GLB's terms now."""
    return {"error_mm": ERROR_MM, "preview_mm": PREVIEW_MM, "maker": provenance.sha(MAKER)}
