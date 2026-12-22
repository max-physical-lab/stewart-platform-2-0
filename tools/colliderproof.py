"""The runtime collider's proof: the compiled mesh queries (space/nbmesh.py) give the verdicts coal gave.

    uv run python -m tools.colliderproof verdicts -n 100000 --seed 7 --workers 4 -o OUT   # this tree's verdicts, per pose (JSON)
    uv run python -m tools.colliderproof compare --a RUNS --b RUNS -o REPORT                         # two trees' verdicts, pose by pose
    uv run python -m tools.colliderproof tables --seed 7 -o OUT                                      # pair level, at the clearance tables' near cells

`verdicts` asks the machine's motion space (space/runtime.py) about a deterministic list of poses (seed, n: the same list in any tree and
shard): the accept/reject of the mesh test under the operational error (`Space.check(pose, meshes=True)`: the probe's stop, its pair and type),
and, where the legs close, the nominal geometry's report (`Collider.check`: the colliding and near pairs, the least clearance). Run it in a
checkout before the change and one after (the two trees' files: `compare`), and `compare` counts every pose the two answer differently. The
poses are four kinds in turn: uniform in boxes of 1.3, 0.7 and 0.4 times the space's extents about home, and the places just either side of
the fast wall (the fast bounds alone refuse where the meshes decide: a pose walked along a line to a random one, `FAST`, then u·(1 ± δ)): the
poses the mesh test is asked at its limit. Poses come from the kinematic and the fast wall only (no coal, no mesh test), so every tree
generates the same list.

`tables` compares coal (space/coal_oracle.py) with the compiled queries at pair level, at the cells where the two-joint clearance tables
(space/clearance.py) split: a cell small enough to have been split to its depth lies on the boundary between clear and short, which is where
a distance sits at the margin: within(base), the distance, and the contact segments at the cell's centre, corners and random points."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

from core import procpool
from space import shard as shardlib

KINDS = (1.3, 0.7, 0.4, None)  # a pose's kind (its index mod 4): a box scale about home; None: about the fast wall
DELTAS = (
    -3e-2,
    -1e-2,
    -1e-3,
    -1e-4,
    1e-4,
    1e-3,
    1e-2,
    3e-2,
    0.1,
)  # the fast wall's neighbourhood along a line: u·(1 + δ)
S: dict = {}  # a worker's engine


def _engine():
    if not S:
        from space.runtime import server

        srv = server()
        S["sp"], S["srv"], S["C"] = srv.space, srv, srv.space.collider
        from core.paths import ASSETS

        ms = json.loads((Path(ASSETS) / "motion_space.json").read_text())
        S["home"] = np.array(ms["home"]["pose"], float)
        S["half"] = np.array([(e["max"] - e["min"]) / 2 for e in ms["extents"]], float)
    return S


def pose_list(seed: int, n: int) -> np.ndarray:
    """n poses, deterministic in (seed, n) and not in the tree: the kinds in turn. The wall's neighbourhood is the kinematic and fast walls only."""
    from space.space import FAST

    e = _engine()
    sp, home, half = e["sp"], e["home"], e["half"]
    rng = np.random.default_rng(seed)
    out = np.empty((n, 6))
    near: list[np.ndarray] = []
    P = sp.platform()
    for i in range(n):
        scale = KINDS[i % 4]
        if scale is not None:
            out[i] = home + rng.uniform(-1, 1, 6) * half * scale
            continue
        if not near:  # a line to a random pose, walked on the fast wall: its stop, and the neighbourhood of it
            P.reset()
            to = home + rng.uniform(-1, 1, 6) * half * 1.3
            w = sp.segment(P, to, meshes=FAST)
            u = float(w["u"])
            near = [x * to for x in (min(max(u * (1 + d), 0.0), 1.0) for d in DELTAS)]  # the line from zero (pose 0)
        out[i] = near.pop()
    return out


def _stop_code(stop) -> tuple[int, str, str]:
    if stop is None:
        return 0, "", ""
    return (
        {"collision": 1, "clearance": 2, "bound": 3}.get(stop.get("type"), 4),
        str(stop.get("a", "")),
        str(stop.get("b", "")),
    )


def verdict(pose: np.ndarray) -> list:
    """[probe code, a, b, nominal: collisions, near, least clearance (mm), the colliding pairs' names] at one pose."""
    e = _engine()
    sp, C = e["sp"], e["C"]
    P = sp.platform()
    stop = sp.check(P, pose.tolist(), True)["stop"]
    code, a, b = _stop_code(stop)
    nominal: list = [None, None, None, []]
    P.reset()
    r = P.solve(pose)
    if r.ok:
        from space.terms import CLEAR

        rep = C.check(C.placement.pose_state(r), CLEAR, sp.limits)
        nominal = [
            len(rep["collisions"]),
            len(rep["near"]),
            float(rep["min_clearance"]),
            sorted(f"{c['a']}|{c['b']}" for c in rep["collisions"]),
        ]
    return [code, a, b, *nominal]


def _work(args: tuple) -> list:
    seed, n, idx = args
    poses = pose_list(seed, n)
    return [(int(i), verdict(poses[i])) for i in idx]


def run_verdicts(a: argparse.Namespace) -> None:
    t0 = time.time()
    idx = shardlib.take(list(range(a.n)), a.shard)
    chunks = [idx[k :: a.workers] for k in range(a.workers)] if a.workers > 1 else [idx]
    rows: dict[int, list] = {}
    if a.workers > 1:
        with procpool.pool(a.workers, initializer=_engine) as ex:
            for part in ex.map(_work, [(a.seed, a.n, c) for c in chunks]):
                rows.update(part)
    else:
        rows.update(_work((a.seed, a.n, idx)))
    out = {
        "seed": a.seed,
        "n": a.n,
        "shard": a.shard,
        "seconds": round(time.time() - t0, 1),
        "rows": {str(i): rows[i] for i in sorted(rows)},
    }
    Path(a.out).write_text(json.dumps(out))
    print(f"{len(rows)} poses in {out['seconds']} s -> {a.out}")


def _read(files: list[str]) -> dict[str, list]:
    rows: dict[str, list] = {}
    for f in files:
        rows.update(json.loads(Path(f).read_text())["rows"])
    return rows


def _nominal_row(x: list, y: list, i: int, nominal: dict) -> None:
    """One pose's nominal reports (the colliding set, the near count, the least clearance) of the two trees, into nominal."""
    if x[3] is None or y[3] is None:
        return
    nominal["compared"] += 1
    if x[6] != y[6]:
        nominal["collision_set_differs"].append({"pose": i, "a": x[6], "b": y[6]})
    if x[4] != y[4]:
        nominal["near_count_differs"].append({"pose": i, "a": x[4], "b": y[4]})
    if x[5] is not None and y[5] is not None and math.isfinite(x[5]) and math.isfinite(y[5]):
        d = abs(x[5] - y[5])
        nominal["max_dmin_diff"] = max(nominal["max_dmin_diff"], d)
        if d > 1e-6:
            nominal["dmin_over_1e-6"].append({"pose": i, "a": x[5], "b": y[5]})


def run_compare(a: argparse.Namespace) -> int:
    ra, rb = _read(a.a), _read(a.b)
    keys = sorted(set(ra) & set(rb), key=int)
    nominal = {
        "compared": 0,
        "collision_set_differs": [],
        "near_count_differs": [],
        "max_dmin_diff": 0.0,
        "dmin_over_1e-6": [],
    }
    rep: dict = {
        "poses": len(keys),
        "unmatched_poses": len(set(ra) ^ set(rb)),
        "accept_agree": 0,
        "reject_agree_same_pair": 0,
        "reject_agree_other_pair": 0,
        "verdict_disagree": [],
        "nominal": nominal,
    }
    kinds: dict[str, int] = {}
    for k in keys:
        x, y, i = ra[k], rb[k], int(k)
        kind = ("box1.3", "box0.7", "box0.4", "wall")[i % 4]
        kinds[kind] = kinds.get(kind, 0) + 1
        if (x[0] == 0) != (y[0] == 0):
            rep["verdict_disagree"].append({"pose": i, "a": x[:3], "b": y[:3]})
        elif x[0] == 0:
            rep["accept_agree"] += 1
        elif x[1:3] == y[1:3]:
            rep["reject_agree_same_pair"] += 1
        else:
            rep["reject_agree_other_pair"] += 1
        _nominal_row(x, y, i, nominal)
    rep["accepted"] = sum(1 for k in keys if ra[k][0] == 0)
    rep["rejected_by_type"] = {
        t: sum(1 for k in keys if ra[k][0] == c)
        for t, c in (("collision", 1), ("clearance", 2), ("bound", 3), ("other", 4))
    }
    rep["kinds"] = kinds
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in rep.items()}, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(rep, indent=1))
    return 1 if rep["verdict_disagree"] or nominal["collision_set_differs"] else 0


def _leaves(child, root):
    out, stack = [], [(root, -math.pi, -math.pi, 2 * math.pi)]
    while stack:
        n, a0, b0, s = stack.pop()
        c = child[n]
        if c < 0:
            out.append((c, a0, b0, s))
            continue
        h = s / 2
        stack += [(root + c + j, a0 + (h if j >= 2 else 0), b0 + (h if j % 2 else 0), h) for j in range(4)]
    return out


def _query(C, oracle, pair: tuple[int, int], s, base: float, q: tuple[float, float], st: dict) -> None:
    """One placement of a pair at the tables' cell point q: within at the margins and the distance, the compiled queries against coal's."""
    i, k = pair
    names = [C.names[i], C.names[k]]
    Rw, tw = _place(len(C.parts), k, *s.T(*q))
    for margin in sorted(
        {0.0, base, base + 0.05, max(base - 0.05, 0.0)}
    ):  # (a negative margin is not asked: every pair's base is at least 0, Collider.bases)
        got, want = C.within(i, k, Rw, tw, margin), oracle.within(i, k, Rw, tw, margin)
        if got != want:
            st["within_disagree"].append({"pair": names, "q": list(q), "margin": margin, "new": got, "coal": want})
        st["within_short" if want else "within_clear"] += 1
    if oracle.within(i, k, Rw, tw, 0.0):  # touching: the contact segments (how many, how long in all)
        (s0, e0), (s1, e1) = C.contacts(i, k, -1, Rw, tw, None), oracle.contacts(i, k, -1, Rw, tw, None)
        len0, len1 = float(np.linalg.norm(e0 - s0, axis=1).sum()), float(np.linalg.norm(e1 - s1, axis=1).sum())
        if len(s0) != len(s1) or abs(len0 - len1) > 1e-6:
            st["contact_disagree"].append(
                {"pair": names, "q": list(q), "new": [len(s0), len0], "coal": [len(s1), len1]}
            )
        st["contact_compared"] += 1
    d, _, _ = C.distance(i, k, Rw, tw, base + 2.0)
    c, _, _ = oracle.distance(i, k, Rw, tw, base + 2.0)
    if math.isfinite(d) and math.isfinite(c) and c > 1e-9:
        st["max_dd"] = max(st["max_dd"], abs(d - c))
        if abs(d - c) > 1e-6:
            st["dd_over_1e-6"].append({"pair": names, "q": list(q), "new": d, "coal": c})
    elif math.isfinite(d) != math.isfinite(c) or (c <= 1e-9) != (d <= 1e-9):
        st["dd_over_1e-6"].append({"pair": names, "q": list(q), "new": d, "coal": c})


def run_tables(a: argparse.Namespace) -> int:
    """Pair level at the tables' deepest cells: the compiled queries against coal's."""
    from space import clearance as cl
    from space.cleartables import Tables
    from space.collide import CLEAR
    from space.coal_oracle import CoalMeshes  # lazy: defers coal (space/coal_oracle.py imports it)

    e = _engine()
    C = e["C"]
    oracle = CoalMeshes(C)
    specs, T = cl.specs(C, CLEAR), Tables.load(C)
    by = {s.n: s for s in specs}
    rng = np.random.default_rng(a.seed)
    st = {
        "pairs": 0,
        "queries": 0,
        "within_disagree": [],
        "contact_disagree": [],
        "max_dd": 0.0,
        "dd_over_1e-6": [],
        "within_short": 0,
        "within_clear": 0,
        "contact_compared": 0,
    }
    smallest = 2 * math.pi / 2**cl.DEPTH
    for n in np.flatnonzero(T.tab >= 0):
        s, t = by[int(n)], int(T.tab[n])
        leaves = [
            x for x in _leaves(T.child, T.root[t]) if x[3] <= 2 * smallest
        ]  # the cells split to (nearly) their depth: on the boundary
        if not leaves:
            continue
        st["pairs"] += 1
        i, k = C.pairs[int(n)][:2]
        base = float(s.base)
        for j in rng.choice(len(leaves), min(a.cells, len(leaves)), replace=False):
            _, a0, b0, size = leaves[j]
            pts = [
                (a0 + size / 2, b0 + size / 2),
                (a0, b0),
                (a0 + size, b0 + size),
                *(rng.uniform(0, 1, (a.points, 2)) * size + [a0, b0]),
            ]
            for qa, qb in pts:
                st["queries"] += 1
                _query(C, oracle, (i, k), s, base, (qa, qb), st)
    print(json.dumps({k: (v if not isinstance(v, list) else len(v)) for k, v in st.items()}, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(st, indent=1))
    return 1 if st["within_disagree"] or st["dd_over_1e-6"] or st["contact_disagree"] else 0


def _place(n: int, k: int, R, t):
    """World placements (R n×3×3, t n×3) with part i at the identity and part k at (R, t): k in i's frame, as the tables' cells give it."""
    Rw, tw = np.tile(np.eye(3), (n, 1, 1)), np.zeros((n, 3))
    Rw[k], tw[k] = R, t
    return Rw, tw


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verdicts")
    v.add_argument("-n", type=int, default=100_000)
    v.add_argument("--seed", type=int, default=7)
    v.add_argument("--workers", type=int, default=1)
    v.add_argument("-o", "--out", required=True)
    shardlib.add(v)
    c = sub.add_parser("compare")
    c.add_argument("--a", nargs="+", required=True)
    c.add_argument("--b", nargs="+", required=True)
    c.add_argument("-o", "--out")
    t = sub.add_parser("tables")
    t.add_argument("--seed", type=int, default=7)
    t.add_argument("--cells", type=int, default=3)
    t.add_argument("--points", type=int, default=3)
    t.add_argument("-o", "--out")
    a = ap.parse_args(argv)
    if a.cmd == "verdicts":
        run_verdicts(a)
        return 0
    return run_compare(a) if a.cmd == "compare" else run_tables(a)


if __name__ == "__main__":
    sys.exit(main())
