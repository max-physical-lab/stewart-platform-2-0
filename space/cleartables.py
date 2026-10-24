"""Every two-joint clearance table (space/clearance.py) of the assembly:
built in parallel (`python -m space clearance`, part of `npm run space`),
saved as web/assets/clearance.npz, and loaded for a collider's probe.

The file is used only for the assembly it was built for (signature: the
partner sweep's — legs, plate, mounts, every collidable part — and the
build's rules); otherwise, or without it, no pair has a table and the fast
mesh test runs on its other certificates (slower, never less safe: a
table only adds a certificate). Where the assets' own space is used (the
host's engine, the space search) a missing or stale file is an error
(require), so their verdicts never depend on whether it was there.
"""

from __future__ import annotations

import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from typing import TYPE_CHECKING

import numpy as np

from . import clearance as cl
from .jsjson import stringify
from .limits import fnv, partner_signature
from .scene import ASSETS, load_scene

if TYPE_CHECKING:
    from .collide import Collider

FILE = "clearance.npz"
_work: tuple[Collider, list[cl.Spec], tuple[np.ndarray, np.ndarray]] | None = None


def signature(rig, catalog, margin) -> str:
    return fnv(stringify([partner_signature(rig, catalog), cl.VERSION, cl.DEPTH, cl.OUTER, margin]))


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
    """Every table -> web/assets/clearance.npz (or out); {tables, nodes, queries, seconds}."""
    from .collide import Collider
    scene = load_scene()
    C = Collider(scene)
    specs = cl.specs(C, margin)
    t0 = time.perf_counter()
    inner = cl.reach_box(scene.rig)
    got: dict[int, tuple[np.ndarray, int]] = {}
    with ProcessPoolExecutor(workers, mp.get_context("spawn"), initializer=_init, initargs=(margin, inner)) as pool:
        for n, (j, child, q) in enumerate(pool.map(_build, range(len(specs)), chunksize=4)):
            got[j] = child, q
            if n % 250 == 0:
                log(f"  {n}/{len(specs)} tables, {time.perf_counter() - t0:.0f} s")
    rows = [got[j] for j in range(len(specs))]
    root = np.concatenate([[0], np.cumsum([len(g[0]) for g in rows])])
    names = np.array([f"{C.names[C.pairs[s.n][0]]}\t{C.names[C.pairs[s.n][1]]}" for s in specs])
    data = {"signature": np.array(signature(scene.rig, scene.catalog, margin)), "margin": np.array(margin),
            "names": names, "joints": np.array([[*s.a, *s.b] for s in specs], np.int64),
            "base": np.array([s.base for s in specs]), "root": root[:-1],
            "child": np.concatenate([g[0] for g in rows]), "inner": np.stack(inner)}
    np.savez_compressed(out or ASSETS / FILE, **data)
    return {"tables": len(specs), "nodes": int(root[-1]), "queries": int(sum(g[1] for g in rows)),
            "seconds": time.perf_counter() - t0}


def require(scene, margin: float, path=None) -> None:
    """The tables for this assembly are there (else ValueError): where the
    assets' own space is used (the host's engine, the space search), a
    missing or stale file is an error, as stale joint tables are."""
    path = path or ASSETS / FILE
    if not path.exists():
        raise ValueError(f"no {path.name}: run `npm run clearance` (part of `npm run space`)")
    with np.load(path) as f:
        sig, built = str(f["signature"]), float(f["margin"])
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
            pair = tuple(str(key).split("\t"))
            n = at.get(pair)
            if n is None and pair in getattr(C, "dropped", ()):  # a what-if without this pair (design/clampcut.py)
                continue
            if n is None:
                raise ValueError(f"{path.name}: no pair {key!r} in this collider")
            tab[n] = t
        return cls(len(C.pairs), d["joints"].astype(np.int64), d["base"].astype(float), d["root"].astype(np.int64),
                   d["child"].astype(np.int32), tab)
