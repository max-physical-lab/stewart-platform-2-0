"""The signature of the motion space the built assets define now (space/space.py space_signature), from
their JSON alone (rig.json, catalog.json, joint_limits.json: ~10 ms, no mesh loaded), so that whoever
runs on a motion_space.json can tell it from the assets it was computed for: twin/constrain.py before it
writes it into the model, balance/plant.py before it runs on it, the cap certifiers before they start."""

from __future__ import annotations

import json
from pathlib import Path

from .collide import CLEAR, SLACK
from .error import ERR
from .scene import ASSETS
from .space import SEARCH, space_signature

INPUTS = ("rig.json", "catalog.json", "joint_limits.json")
_cache: dict = {}


def assets_signature(assets: Path = ASSETS) -> str:
    """space_signature of the space `assets` define (CLEAR, ERR and the search as this code has them).
    Remembered per directory while its three files stay as they are and the code constants it
    hashes (CLEAR, SLACK, ERR, SEARCH) are the same: a long-lived process that edits them notices."""
    files = [Path(assets) / f for f in INPUTS]
    for f in files:
        if not f.exists():
            raise RuntimeError(f"no {f.parent.name}/{f.name}: run `npm run assets`")
    code = (CLEAR, SLACK, tuple(sorted(ERR.items())), SEARCH)
    stamp = (code, tuple((s.st_mtime_ns, s.st_size) for s in (f.stat() for f in files)))
    key = Path(assets).resolve()
    hit = _cache.get(key)
    if hit is None or hit[0] != stamp:
        rig, catalog, limits = (json.loads(f.read_text()) for f in files)
        hit = _cache[key] = (stamp, space_signature(rig, catalog, limits, CLEAR, dict(ERR)))
    return hit[1]
