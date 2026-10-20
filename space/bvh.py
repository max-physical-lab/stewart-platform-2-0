"""Coal BVHs of part meshes (space/collide.py) and their cache across the
colliders of design variants (design/)."""

from __future__ import annotations

from collections import OrderedDict

import coal
import numpy as np


def _bvh(V: np.ndarray, F: np.ndarray):
    m = coal.BVHModelOBBRSS()
    m.beginModel(len(F), len(V))
    m.addVertices(V)
    m.addTriangles(F)
    m.endModel()
    return m


def _has_area(mesh) -> bool:
    tri = mesh.V[mesh.F]
    return bool((np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) > 0).any())


class BVHs:
    """Coal BVHs by mesh (identity; a mesh is never changed), the least recently
    used dropped past `size`: the colliders of a study's variants share their
    parts' BVHs, and each variant's own new meshes (its plate disk) age out."""

    def __init__(self, size: int = 4096):
        self.size, self._d = size, OrderedDict()

    def __call__(self, mesh):
        """-> (BVH, whether the mesh has a facet with area)."""
        hit = self._d.get(id(mesh))
        if hit and hit[0] is mesh:  # the mesh is held: its id stays its own
            self._d.move_to_end(id(mesh))
            return hit[1:]
        out = (_bvh(mesh.V, mesh.F), _has_area(mesh))
        self._d[id(mesh)] = (mesh, *out)
        while len(self._d) > self.size:
            self._d.popitem(last=False)
        return out

    def __len__(self) -> int:
        return len(self._d)


class Transforms:
    """Every part's coal transform (R, t: parts×…), made when first asked
    (the same Transform3s(R[n], t[n]) as Collider._transforms): a probe
    under the error ball asks for a few of the ~100 its candidates name."""

    __slots__ = ("R", "t", "tf")

    def __init__(self, R, t):
        self.R, self.t = R, t
        self.tf: list[coal.Transform3s | None] = [None] * len(R)

    def __getitem__(self, n):
        x = self.tf[n]
        if x is None:
            x = self.tf[n] = coal.Transform3s(self.R[n], self.t[n])
        return x
