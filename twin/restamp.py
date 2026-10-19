"""CLI: collision.npz stamped again by the current code, its key kept — for a
change to the generator (twin/tessellation.py GENERATOR) that leaves the
meshes as they are. The meshes are made again and refused unless every
array is the file's (the reversed flags may be added: no clearance depends
on them, so the key stays); the motion space's tables, keyed to it
(space/scene.py mesh_key), stay current.

    uv run python -m twin.restamp

A collision.npz from before its key was stored kept the hash of its bytes
as its key (what the space signed then): that is the key it keeps.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

import numpy as np

from .build import ASSETS, DEFAULT_STEP, assemble
from .deflection import collision_arrays, colliding
from .tessellation import KEYED, collision_stamp

SAME = KEYED  # what must not change (the key's); reversed may be new


def restamp(parts, path: Path) -> str:
    """path's collision.npz restamped (parts: the build's) -> its key."""
    new = collision_arrays(parts)
    with np.load(path) as z:
        old = {k: z[k] for k in z.files}
    for k in SAME + (("reversed",) if "reversed" in old else ()):
        if k not in old:
            raise ValueError(f"restamp: {path.name} predates {k} (the certificates): npm run build")
        if not np.array_equal(old[k], new[k]):
            raise ValueError(f"restamp: {k} differs from {path.name}'s: the meshes changed, npm run build")
    key = str(old["key"]) if "key" in old else hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    tmp = path.with_name(path.stem + ".restamp.npz")
    try:
        np.savez_compressed(tmp, stamp=np.array(collision_stamp(path.parent / "model.glb")), key=np.array(key), **new)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return key


def main(argv: list[str]) -> None:
    t0 = time.time()
    parts, catalog = assemble(Path(argv[0]) if argv else DEFAULT_STEP)[:2]
    parts = colliding(parts, catalog)
    key = restamp(parts, ASSETS / "collision.npz")
    print(f"{ASSETS / 'collision.npz'}: stamped again, key {key} kept, {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:])
