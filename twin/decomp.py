"""A closed mesh as convex pieces (contact proxies, twin/proxies.py rule shape "decomp"): CoACD (coacd 1.0.14, seed 0,
so deterministic), the concave-aware cut that a slab or a step cut cannot make: a fat hull's overflow lies inside each
slab, so a cut along one axis leaves the sum of the slabs' hulls at about the hull's volume (crank_yoke clamp_b: 2.40x
with 6 slabs, 2.31x with 5 R1 pieces; measured on j8 and j9). One convex piece per geom; each piece is grown by the
proxies' PAD (twin/outer.py), and the union covers the mesh (test_decomp.py checks it).
"""

from __future__ import annotations

import coacd
import numpy as np

THRESHOLD = 0.05  # CoACD's concavity threshold (its default: a piece's concavity is at most this, relative)


def convex_pieces(pts: np.ndarray, faces: np.ndarray) -> list[np.ndarray]:
    """The vertices (mm) of each convex piece of the closed mesh (pts, faces, outward)."""
    parts = coacd.run_coacd(coacd.Mesh(np.asarray(pts, float), np.asarray(faces, int)), threshold=THRESHOLD)
    return [np.asarray(v, float) for v, _ in parts]
