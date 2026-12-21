"""The display GLB's terms, its term in the provenance record (source/provenance.py "display GLB", twin/display.py).

the display GLB in web/assets is the render model (model GLB) simplified within ERROR of each part's extent: what the interactive pages
draw, baked once at `npm run assets` instead of simplified in every page at load (#488). Its record holds the hash of model GLB it was
made from (the input) and these terms: the bound, the version of the bake, the simplifier's code (hwc's simplify.js, the page's own
function, the bake runs the same) and the library's version (meshoptimizer 1.3.0, the page's CDN file: package.json pins it).

Imports nothing heavy: the real hub's judge reads it (assets/assetsfresh.py display_check).
"""

from __future__ import annotations

from pathlib import Path

import hwc

from source import provenance

VERSION = 1  # the bake's output: its vertices, indices and normals layout (twin/display.mjs)
ERROR = 0.003  # relative to each part's own extent (0.07 mm on a 22 mm bearing): the one number of the pages' draw bound (#474)
SIMPLIFIER = "meshoptimizer@1.3.0"  # the library both the bake (node_modules) and the page's CDN load; test_display_glb pins package.json to it
SIMPLIFY_JS = (
    Path(hwc.__file__).parent / "web" / "shared" / "simplify.js"
)  # the pinned hw-console's simplifier, read where the bake reads it


def display_terms() -> dict:
    """The display GLB's terms now."""
    return {"version": VERSION, "error": ERROR, "simplifier": SIMPLIFIER, "simplify_js": provenance.sha(SIMPLIFY_JS)}
