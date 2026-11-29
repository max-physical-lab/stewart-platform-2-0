"""A closed mesh as convex pieces (contact proxies, twin/proxies.py rule shape "decomp"): CoACD, the concave-aware cut that a
slab or a step cut cannot make: a fat hull's overflow lies inside each slab, so a cut along one axis leaves the sum of the
slabs' hulls at about the hull's volume (crank_yoke clamp_b: 2.40x with 6 slabs, 2.31x with 5 R1 pieces; measured on j8 and
j9). One convex piece per geom; each piece is grown by the proxies' PAD (twin/outer.py), and the union covers the mesh
(tests/test_decomp.py checks it).

Determinism: CoACD is seeded (SEED) and pinned (coacd==1.0.14 in pyproject.toml); the pieces are cached on disk under a key
of (CoACD version, PARAMS, the mesh's bytes): the same key gives the same pieces (the cache changes no output). The misses
run in a process pool, one decomposition per process.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
from importlib.metadata import version
from typing import Any
from pathlib import Path

import coacd
import numpy as np

THRESHOLD = 0.05  # CoACD's concavity threshold (its default: a piece's concavity is at most this, relative)
MAX_PIECES = 48  # the most convex pieces a part is cut into: crank_yoke clamp_b, measured: 8 → 2.91×, 16 → 2.19×,
# 32 → 1.87×, 48 → the rod_yoke/clamp_b of leg 4 (2.09× at 32), unbounded (86) → 1.51×; each piece is a MuJoCo geom, so the count is the simulator's cost too
SEED = 0  # CoACD's random search: pinned, so the same mesh gives the same pieces (coacd==1.0.14, pyproject.toml)
PARAMS = {"threshold": THRESHOLD, "seed": SEED}
# outside the checkout: a cloud job runs in a fresh checkout, and the cache must survive across jobs on the box
CACHE = Path(os.environ.get("SP2_DECOMP_CACHE", Path.home() / ".cache" / "sp2-decomp"))


def _key(pts: np.ndarray, faces: np.ndarray, max_pieces: int) -> str:
    h = hashlib.sha256(json.dumps({"coacd": version("coacd"), "max_pieces": max_pieces, **PARAMS}, sort_keys=True).encode())
    h.update(np.ascontiguousarray(pts, float).tobytes())
    h.update(np.ascontiguousarray(faces, np.int64).tobytes())
    return h.hexdigest()[:32]


def _run(job) -> list[np.ndarray]:
    """One decomposition (a pool worker: top level, picklable)."""
    pts, faces, max_pieces = job
    parts = coacd.run_coacd(coacd.Mesh(np.asarray(pts, float), np.asarray(faces, int)), threshold=THRESHOLD,
                            max_convex_hull=max_pieces, seed=SEED)
    return [np.asarray(v, float) for v, _ in parts]


def decompose(pts: np.ndarray, faces: np.ndarray, max_pieces: int = MAX_PIECES) -> list[np.ndarray]:
    """One mesh's convex pieces, computed in this process (no pool: the plane cuts' halves, one at a time)."""
    return _run((pts, faces, max_pieces))


def _load(f: Path) -> list[np.ndarray] | None:
    if not f.exists():
        return None
    with np.load(f) as z:
        return [z[f"p{j}"] for j in range(int(z["n"]))]


def _store(f: Path, pieces: list[np.ndarray]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(f".{os.getpid()}.tmp.npz")
    arrays: dict[str, Any] = {"n": np.array(len(pieces)), **{f"p{j}": p for j, p in enumerate(pieces)}}
    with tmp.open("wb") as fh:
        np.savez(fh, **arrays)
    os.replace(tmp, f)


def convex_pieces_many(inputs: list[tuple[np.ndarray, np.ndarray]], max_pieces: int = MAX_PIECES) -> list[list[np.ndarray]]:
    """Each input's convex pieces (mm), in order: from the cache where its key is there, the rest in a process pool."""
    keys = [_key(p, f, max_pieces) for p, f in inputs]
    out: list[list[np.ndarray] | None] = [_load(CACHE / f"{k}.npz") for k in keys]
    miss = [i for i, o in enumerate(out) if o is None]
    if miss:
        jobs = [(inputs[i][0], inputs[i][1], max_pieces) for i in miss]
        with cf.ProcessPoolExecutor(min(len(jobs), os.cpu_count() or 1)) as ex:
            for i, pieces in zip(miss, ex.map(_run, jobs)):
                out[i] = pieces
                _store(CACHE / f"{keys[i]}.npz", pieces)
    return out  # type: ignore[return-value]  # every entry is set: from the cache or the pool


def convex_pieces(pts: np.ndarray, faces: np.ndarray, max_pieces: int = MAX_PIECES) -> list[np.ndarray]:
    """The convex pieces of one closed mesh (pts mm, faces outward)."""
    return convex_pieces_many([(pts, faces)], max_pieces)[0]
