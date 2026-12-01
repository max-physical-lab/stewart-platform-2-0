"""The signature of the motion space the built assets define now (space/space.py space_signature), from
their JSON and their own collision.npz's stored key (rig.json, catalog.json, joint_limits.json; the key through
space/limits.py slacked: ~10 ms, no mesh loaded), so that whoever
runs on a motion_space.json can tell it from the assets it was computed for: space/constrain.py before it
writes it into the model, plant/plant.py before it runs on it, the cap certifiers before they start."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from .terms import CLEAR, SLACK, SLACK_RULE
from .error import ERR
from .scene import ASSETS, mesh_key
from .space import SEARCH, space_signature

INPUTS = ("rig.json", "catalog.json", "joint_limits.json")
_cache: dict = {}


def assets_signature(assets: Path = ASSETS) -> str:
    """space_signature of the space `assets` define (CLEAR, ERR and the search as this code has them).
    Remembered per directory while its three files (and the collision meshes' key) stay as they are and the code constants it
    hashes (CLEAR, SLACK, SLACK_RULE, ERR, SEARCH) are the same: a long-lived process that edits them notices."""
    files = [Path(assets) / f for f in INPUTS]
    for f in files:
        if not f.exists():
            raise RuntimeError(f"no {f.parent.name}/{f.name}: run `npm run assets`")
    if SLACK and not (Path(assets) / "collision.npz").exists():  # its meshes' key is part of the signature (space/limits.py slacked)
        raise RuntimeError(f"no {Path(assets).name}/collision.npz: run `npm run assets`")
    if SLACK:
        try:
            mesh_key(Path(assets))
        except ValueError as e:  # a collision.npz without its key: a judge says so, it does not crash
            raise RuntimeError(str(e) if "has no key" in str(e) else f"{Path(assets).name}/collision.npz is unreadable ({e}): run `npm run assets`") from None
        except (OSError, EOFError, zipfile.BadZipFile) as e:  # empty, cut short or not a zip
            raise RuntimeError(f"{Path(assets).name}/collision.npz is unreadable ({e.__class__.__name__}): run `npm run assets`") from None
    code = (CLEAR, SLACK, SLACK_RULE, tuple(sorted(ERR.items())), SEARCH)
    keyed = [f for f in (Path(assets) / "collision.npz",) if f.exists()]  # the meshes' key slacked reads (mesh_key): these assets' own
    stamp = (code, tuple((s.st_mtime_ns, s.st_size) for s in (f.stat() for f in files + keyed)))
    key = Path(assets).resolve()
    hit = _cache.get(key)
    if hit is None or hit[0] != stamp:
        rig, catalog, limits = (json.loads(f.read_text()) for f in files)
        hit = _cache[key] = (stamp, space_signature(rig, catalog, limits, CLEAR, dict(ERR), Path(assets)))
    return hit[1]
