"""Every two-joint clearance table (space/clearance.py) of the assembly:
built in parallel (`python -m space clearance`, part of `npm run space`),
saved as web/assets/clearance.npz, and loaded for a collider's probe.

The file is used only for the assembly it was built for (signature: the
inputs the tables read, the code that makes them and the libraries; see
signature); otherwise, or without it, no pair has a table and the fast
mesh test runs on its other certificates (slower, never less safe: a
table only adds a certificate). Where the assets' own space is used (the
host's engine, the space search) a missing or stale file is an error
(require), so their verdicts never depend on whether it was there. A build
whose file already carries the current signature is kept, not remade.
"""

from __future__ import annotations

import copy
import time
import zipfile
from importlib.metadata import version
from typing import TYPE_CHECKING

import numpy as np

from core import procpool
from core.rig import physics
from . import clearance as cl
from .clearstamp import VERSION
from .jsjson import stringify
from .limits import fnv
from .scene import ASSETS, load_scene, mesh_key

if TYPE_CHECKING:
    from .collide import Collider

FILE = "clearance.npz"
_work: tuple[Collider, list[cl.Spec], tuple[np.ndarray, np.ndarray]] | None = None


def signature(rig, catalog, margin) -> str:
    """What the tables are made of, so that equal signatures mean equal tables: the rig as the physics reads it (core/rig.py
    physics) and the catalog as read (the
    geometry of every part and joint, the placement, the names the pairs are keyed by), the collision meshes (mesh_key:
    their vertices, faces, slack and certificates), the margin, the tables' rules (space/clearstamp.py VERSION,
    space/clearance.py DEPTH and OUTER; tests/test_clearstamp.py pins VERSION to what the build computes, #352, #752) and the versions of the libraries that compute the
    distances (coal) and the frames (numpy)."""
    return fnv(
        stringify(
            [physics(rig), catalog, mesh_key(), margin, VERSION, cl.DEPTH, cl.OUTER, version("coal"), version("numpy")]
        )
    )


def _stored(path) -> tuple[str, float, int] | None:
    """(signature, margin, tables) of a built file; None when there is none or it cannot be read (a build cut short)."""
    try:
        with np.load(path) as f:
            return str(f["signature"]), float(f["margin"]), len(f["names"])
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
        return None


def _init(margin, inner):
    global _work
    from .collide import Collider

    C = Collider(load_scene())
    _work = C, cl.specs(C, margin), inner


def _build(j):
    assert _work is not None
    C, specs, (lo, hi) = _work
    s = specs[j]
    child, queries = cl.build(C, s, (lo[s.a], hi[s.a], lo[s.b], hi[s.b]))
    return j, child, queries


def build(workers: int, margin: float, out=None, log=print) -> dict:
    """Every table -> web/assets/clearance.npz (or out), unless the file there already carries this signature and margin
    ({skipped, tables, path}); else {tables, nodes, queries, seconds}."""
    from .collide import Collider

    scene = load_scene()
    path = out or ASSETS / FILE
    sig = signature(scene.rig, scene.catalog, margin)
    stored = _stored(path)
    if stored is not None and stored[0] == sig and stored[1] == margin:
        return {"skipped": True, "tables": stored[2], "path": path}
    C = Collider(scene)
    specs = cl.specs(C, margin)
    t0 = time.perf_counter()
    inner = cl.reach_box(scene.rig)
    got: dict[int, tuple[np.ndarray, int]] = {}
    with procpool.pool(workers, initializer=_init, initargs=(margin, inner)) as pool:
        for n, (j, child, q) in enumerate(pool.map(_build, range(len(specs)), chunksize=4)):
            got[j] = child, q
            if n % 250 == 0:
                log(f"  {n}/{len(specs)} tables, {time.perf_counter() - t0:.0f} s")
    rows = [got[j] for j in range(len(specs))]
    root = np.concatenate([[0], np.cumsum([len(g[0]) for g in rows])])
    names = np.array([f"{C.names[C.pairs[s.n][0]]}\t{C.names[C.pairs[s.n][1]]}" for s in specs])
    data = {
        "signature": np.array(sig),
        "margin": np.array(margin),
        "names": names,
        "joints": np.array([[*s.a, *s.b] for s in specs], np.int64),
        "base": np.array([s.base for s in specs]),
        "root": root[:-1],
        "child": np.concatenate([g[0] for g in rows]),
        "inner": np.stack(inner),
    }
    np.savez_compressed(path, **data)
    return {
        "tables": len(specs),
        "nodes": int(root[-1]),
        "queries": int(sum(g[1] for g in rows)),
        "seconds": time.perf_counter() - t0,
    }


def require(scene, margin: float, path=None) -> None:
    """The tables for this assembly are there (else ValueError): where the
    assets' own space is used (the host's engine, the space search), a
    missing or stale file is an error, as stale joint tables are."""
    path = path or ASSETS / FILE
    stored = _stored(path)
    if stored is None:
        raise ValueError(f"no {path.name}: run `npm run clearance` (part of `npm run space`)")
    sig, built, _ = stored
    if built != margin or sig != signature(scene.rig, scene.catalog, margin):
        raise ValueError(f"{path.name} was built for another assembly or margin: run `npm run clearance`")


class Tables:
    """A collider's tables as the kernel takes them: per pair its table (−1:
    none), per table its joints (leg, joint, leg, joint), the base its CLEAR
    cells clear and its root, the nodes (space/nbclear.py)."""

    def __init__(self, n_pairs, joints=None, base=None, root=None, child=None, tab=None):
        self.tab = np.full(n_pairs, -1, np.int64) if tab is None else tab
        self.joints = np.zeros((0, 4), np.int64) if joints is None else joints
        self.base = np.zeros(0) if base is None else base
        self.root = np.zeros(0, np.int64) if root is None else root
        self.child = np.full(1, -1, np.int32) if child is None else child
        m = 4 * cl.DEPTH + 4
        self.stack = (np.empty(m, np.int64), np.empty(m), np.empty(m), np.empty(m))

    @property
    def args(self):
        return self.tab, self.joints, self.base, self.root, self.child, *self.stack

    def lane(self) -> Tables:
        """The same tables with a search stack of their own: for a thread of its own."""
        c = copy.copy(self)
        c.stack = tuple(np.empty_like(a) for a in self.stack)
        return c

    def __len__(self):
        return len(self.root)

    @classmethod
    def load(cls, C, path=None) -> "Tables":
        """The tables for collider C (a Tables without any where the file is missing or another assembly's)."""
        path = path or ASSETS / FILE
        empty = cls(len(C.pairs))
        if not path.exists():
            return empty
        with np.load(path) as f:
            d = {k: f[k] for k in f.files}
        if str(d["signature"]) != signature(C.rig, C.catalog, float(d["margin"])):
            return empty
        at: dict[tuple[str, ...], int] = {(C.names[i], C.names[k]): n for n, (i, k, *_) in enumerate(C.pairs)}
        tab = empty.tab.copy()
        for t, key in enumerate(d["names"]):
            n = at.get(tuple(str(key).split("\t")))
            if n is None:
                raise ValueError(f"{path.name}: no pair {key!r} in this collider")
            tab[n] = t
        return cls(
            len(C.pairs),
            d["joints"].astype(np.int64),
            d["base"].astype(float),
            d["root"].astype(np.int64),
            d["child"].astype(np.int32),
            tab,
        )
