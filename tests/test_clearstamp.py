"""The clearance tables' version (space/clearstamp.py VERSION, #352): the tables are signed with their inputs and VERSION, not with a
hash of their code (that threw the ~10-minute tables away on any edit in their import closure). This pins VERSION with what the build
computes on a small scene made here (pairs, placements, reach box, quadtrees, the file's arrays; 0.1 s, no assets), so an edit that
leaves the results alone needs nothing (#752: a fingerprint of the closure's text went red on every refactor in it). When they move:
  - the tables change (a rule, a tolerance, the pair walk): bump VERSION, run `npm run clearance` (~10 min on felix), then pin the new pair;
  - only the scene's result does (the file gains an array the query does not read): pin the new digest with VERSION unchanged, and say why.
The judge (#216) reads the version as a provenance term without importing the tables' code."""

from __future__ import annotations

import contextlib
import hashlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.spatial import ConvexHull

from core.rot import rot
from source import provenance
from space import clearstamp, cleartables, collide, tracked_platform
from space.pairs import Member
from space.terms import CLEAR

ROOT = Path(__file__).resolve().parent.parent

# (VERSION, the digest of the tables built from the scene below)
PIN = (2, "d96f0d02cac1fcea")


def _scene():
    """A collider of six random boxes on a random rig: both anchors of a pair's chain (frame and plate) and both joint signs occur."""
    rng = np.random.default_rng(752)

    def unit():
        w = rng.standard_normal(3)
        return w / np.linalg.norm(w)

    def frame():
        return {"R": rot(unit(), rng.uniform(0.3, 2.5)).ravel().tolist(), "t": rng.uniform(-9, 9, 3).tolist()}

    def joint():
        return {"point": rng.uniform(-6, 6, 3).tolist(), "dir": unit().tolist()}

    def part(leg, body, group):
        V = rng.uniform(-1, 1, (8, 3)) * [7, 3, 2] + rng.uniform(-4, 4, 3)
        slot = 0 if body == 0 else 1 if body < 0 else 2 + 6 * leg + body - 1
        return {"slot": slot, "m": Member(leg, body, group), "V": V, "F": np.asarray(ConvexHull(V).simplices, np.int64)}

    rig = {
        "legs": [{"mount": frame(), "joints": [joint() for _ in range(6)]} for _ in range(6)],
        "bodies": ["crank", "crank_yoke", "rod", "rod_yoke", "fork", "mount"],
        "platform": {"zero_placement": frame()},
    }
    parts = [
        part(-1, 0, "static"),
        part(-1, -1, "platform"),
        part(0, 1, "L0B1"),
        part(0, 2, "L0B2"),
        part(0, 3, "L0B3"),
    ]
    parts += [part(0, 4, "L0B4"), part(0, 5, "L0B5"), part(0, 6, "platform"), part(1, 1, "L1B1"), part(1, 4, "L1B4")]
    parts += [part(1, 5, "L1B5"), part(2, 1, "L2B1"), part(2, 5, "L2B5"), part(3, 6, "platform")]
    pairs = [(i, k, "pair", -1, False) for i in range(len(parts)) for k in range(i + 1, len(parts))]

    class Collider:  # space/collide.py Collider as the build reads it (a class: clearance.py keys its BVH cache by a weak reference)
        pass

    C = Collider()
    C.__dict__.update(rig=rig, catalog={}, placement=None, parts=parts, pairs=pairs)
    C.__dict__.update(names=[f"part{n}" for n in range(len(parts))], bases=lambda margin: np.full(len(pairs), margin))
    return C


class _Reach:
    """space/tracked_platform.py Platform as reach_box asks it: joint angles linear in the sampled pose (the box's rule, not the IK)."""

    def __init__(self, rig):
        self.q = np.zeros((6, 6))

    def save(self):
        return None

    def restore(self, state):
        pass

    def last_q(self):
        return np.zeros((6, 6))

    def solve(self, pose):
        return SimpleNamespace(
            ok=True, q=np.outer(np.linspace(0.6, 1.1, 6), pose * [0.004, 0.003, 0.005, 0.01, 0.012, 0.008])
        )


@contextlib.contextmanager
def _here(workers, initializer, initargs):
    """core/procpool.py pool, in this process (where the scene is)."""
    initializer(*initargs)
    yield SimpleNamespace(map=lambda f, items, **_: map(f, items))


def _tables(tmp_path, monkeypatch, margin=0.3) -> dict:
    C = _scene()
    monkeypatch.setattr(tracked_platform, "Platform", _Reach)
    monkeypatch.setattr(collide, "Collider", lambda scene: C)
    monkeypatch.setattr(cleartables, "load_scene", lambda: C)
    monkeypatch.setattr(cleartables, "mesh_key", lambda: "scene")
    monkeypatch.setattr(cleartables.procpool, "pool", _here)
    cleartables.build(1, margin, out=tmp_path / "tables.npz", log=lambda *_: None)
    with np.load(tmp_path / "tables.npz") as f:
        return {k: f[k] for k in f.files}


def test_the_tables_are_versioned_with_what_they_compute(tmp_path, monkeypatch):
    got = _tables(tmp_path, monkeypatch)
    h = hashlib.sha256()
    for key in sorted(set(got) - {"signature", "margin"}):  # the signature is VERSION and the inputs, not a result
        a = got[key]
        h.update(key.encode() + repr(a.shape).encode() + (np.round(a, 9) + 0.0 if a.dtype.kind == "f" else a).tobytes())
    assert len(got["names"]) >= 8 and (got["child"] == -1).any() and (got["child"] == -2).any(), (
        "the scene exercises too little"
    )
    assert (clearstamp.VERSION, h.hexdigest()[:16]) == PIN, (
        f"the clearance tables' results changed: {PIN} -> ({clearstamp.VERSION}, {h.hexdigest()[:16]!r}). If the real tables change, "
        "bump VERSION (space/clearstamp.py) and run `npm run clearance`; either way, pin the pair in tests/test_clearstamp.py PIN"
    )


def test_the_judge_reads_the_version_and_the_margin():
    assert clearstamp.clearance_terms() == {"version": clearstamp.VERSION, "clear": CLEAR}


def test_the_judge_reads_the_term_from_the_registry():
    assert provenance.terms_now("clearance.npz") == clearstamp.clearance_terms()


def test_a_recorded_term_that_no_longer_holds_is_stale(tmp_path):
    """The broken variant: tables recorded under another version are refused; the same version is not."""
    path = tmp_path / "web" / "assets" / "provenance.json"
    terms = clearstamp.clearance_terms()
    provenance.record(
        "clearance.npz",
        "space clearance",
        "npm run clearance",
        [clearstamp.ROOT],
        [],
        {**terms, "version": terms["version"] - 1},
        path=path,
    )
    assert provenance.stale("clearance.npz", None, terms, path) == ["term version"]
    provenance.record("clearance.npz", "space clearance", "npm run clearance", [clearstamp.ROOT], [], terms, path=path)
    assert provenance.stale("clearance.npz", None, terms, path) == []


def test_the_term_loads_no_collision_library():
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nfrom space import clearstamp\nclearstamp.clearance_terms()\nprint(int('coal' in sys.modules), int('numba' in sys.modules))"
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, cwd=ROOT
    ).stdout.split()
    assert out == ["0", "0"]
