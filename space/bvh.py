"""The triangle trees of part meshes (space/nbtree.py) the exact mesh queries walk (space/nbmesh.py), and their cache across the colliders
of design variants (design/). A hub's colliding parts are one packed set mapped read-only from one copy per machine (source/arrays.py)."""

from __future__ import annotations

from collections import OrderedDict
from typing import cast

import numpy as np

from source.arrays import shared

from . import nbobb, nbtree
from .nbobb import Boxes
from .nbtree import Packed


def trees(kind: str, meshes: list) -> Packed:
    """The parts' triangle trees, packed (nbtree.pack): ~200 MB a hub's main, wall gate and planner would each build in ~3 s, built
    once per machine and meshes, and mapped read-only (source/arrays.py; every kernel only reads them)."""
    return cast(
        Packed,
        shared(
            kind, __file__, [a for m in meshes for a in m], lambda: nbtree.pack([nbtree.build(V, F) for V, F in meshes])
        ),
    )


def boxes(kind: str, meshes: list, T: Packed) -> Boxes:
    """The oriented boxes of the trees T of `meshes` (nbobb.fit), mapped as trees() are: built once per machine and meshes (~15 s of the
    eigen decompositions of ~1.1 M nodes), never written."""
    return cast(Boxes, shared(kind, __file__, [a for m in meshes for a in m], lambda: nbobb.fit(T[0], T[1], T[2])))


def has_area(mesh) -> bool:
    tri = mesh.V[mesh.F]
    return bool((np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) > 0).any())


class BVHs:
    """Triangle trees (with their boxes) by mesh (identity; a mesh is never changed), the least recently used dropped past `size`: the colliders of a study's
    variants share their parts' trees, and each variant's own new meshes (its plate disk) age out."""

    def __init__(self, size: int = 4096):
        self.size, self._d = size, OrderedDict()

    def __call__(self, mesh):
        """-> (tree, whether the mesh has a facet with area)."""
        hit = self._d.get(id(mesh))
        if hit and hit[0] is mesh:  # the mesh is held: its id stays its own
            self._d.move_to_end(id(mesh))
            return hit[1:]
        out = (nbobb.of(nbtree.build(mesh.V, mesh.F)), has_area(mesh))
        self._d[id(mesh)] = (mesh, *out)
        while len(self._d) > self.size:
            self._d.popitem(last=False)
        return out

    def __len__(self) -> int:
        return len(self._d)
