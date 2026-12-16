"""RL's certified pose box (space/box.py) over processes, and its file: box_A JSON in design/ (written here, read by
the RL region loader; docs/workflow.md), of the motion space it was certified in (its spaceSignature: a consumer that
finds another refuses it, `load`).

    uv run python -m space.boxrun [--axes x,y,z,roll,pitch] [--limit 8,8,5,15,15 (box.py LIMIT)] [--cover] [--workers n]
        [--pivot <c_z mm> | <ball>] [--out path]

--pivot certifies the box in the pivot frame (space/box.py: u's tilt turns the plate about c = [0, 0, c_z], a
ball's name reads its pivot from motion_space JSON home.balance) and writes box_P JSON in design/ by default;
without it, the pose box, bit for bit as before, to box_A JSON in design/.

The unit of work is a node, not a cell: a layer's base-lattice corners not yet known go out to the workers
in even chunks (each checked once in the whole run; neighbouring cells share 2^(n-1) of their corners, so
cells in chunks would check a node once per chunk that meets it, and a chunk of the cells by a wall ran
alone for most of a layer). The parent keeps every base node's level; a cell whose corners cover it closes
there, a corner below the least ball fails it there (close()'s first step, the same verdict and stop), and
only the rest go out to refine (space/box.py close, seeded with their corners), in blocks of neighbours, and
only those before the layer's first cell failing at its corners (the face stops there). The box (lo,
hi, faces, cells) is the same for any split, and the same as certify_box's serial run; `nodes` (the checks
paid) is not: a refined cell's sub-nodes are memoised per worker, so two workers may check one twice."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from pathlib import Path

import numpy as np

from core import procpool
from .box import AXES, COVER, DEPTH, LIMIT, Closer, arm_of, base, certify_box, frame, need, pose_of, why
from .cores import workers
from .project import LADDER
from .scene import ASSETS
from core import durable

ASSET = (
    Path(__file__).resolve().parent.parent / "design" / "box_A.json"
)  # written here; the committed copy was pruned in 92f2ebd1
PIVOT_ASSET = ASSET.with_name("box_P.json")  # the pivot frame's (--pivot): written beside box A, no reader yet
CHUNKS = 16  # node and refine chunks per worker in a layer (even work: the slowest chunk sets the layer's time)
BLOCK = 4  # base cells a side of a block of cells to refine sent to one worker

_closer: Closer | None = None  # a worker process's own (coal holds the GIL, so not threads)


def _start(signature: str, home, axes, own, pivot=None) -> None:
    global _closer
    from space.runtime import server

    srv = server()
    if srv.signature != signature:
        raise SystemExit(
            f"box: the workers' motion space is another ({srv.signature} vs {signature}): run `npm run space`"
        )
    _closer = Closer(srv.space, home, axes, own, pivot)


def _probe(keys):
    assert _closer is not None  # set by _start
    before = _closer.checks()
    return [_closer.nodes.probe(k) for k in keys], _closer.checks() - before


def _refine(jobs):
    assert _closer is not None
    before, out = _closer.checks(), []
    for lo, seeds in jobs:
        for k, v in seeds:
            _closer.nodes.got.setdefault(k, (v, None))
        out += _closer([lo])
    return out, _closer.checks() - before


class Pool:
    """certify_box's run over a process pool: base cells -> results in order, and the checks they cost.
    ex: anything with map(f, items) running _probe/_refine against the workers' Closer. The parent's table
    holds every base node's level (int8 over the lattice `limit` allows; −2: not checked yet)."""

    def __init__(self, ex, n: int, axes, home, limit, e: float, rho: float, own: bool, log=None, pivot=None):
        self.ex, self.n, self.total = ex, n, 0
        self.log = log or (lambda m: print(m, flush=True))
        self.axes, self.e, self.rho, self.own = tuple(axes), e, rho, own
        self.c = frame(home, pivot)  # the workers' Closer has the same (main's initargs)
        self.arm = arm_of(self.c)
        self.half = base(axes, e, rho, own, self.arm)
        self.one, self.least = 2**DEPTH, 1 if own else 0
        self.idx, self.step = [AXES.index(a) for a in axes], 2 * self.half / 2**DEPTH
        self.home = np.asarray(home, float)
        self.reach = np.array([math.floor(limit[i] / (2 * self.half[i])) for i in range(len(axes))])
        if (self.reach < 1).any():
            raise ValueError(
                f"box: limit {limit} below one base cell {[round(2 * v, 3) for v in self.half]} on an axis"
            )
        self.level = np.full(2 * self.reach + 1, -2, np.int8)
        self.stop: dict = {}  # base key -> the stop of a node with no ball
        self.corner = np.array(list(itertools.product((0, 1), repeat=len(axes))))  # close()'s order

    def __call__(self, cells) -> list:
        t0 = time.time()
        c = np.asarray(cells, int)[:, None, :] + self.corner[None]  # (cells, 2^n, n) base keys
        assert (np.abs(c) <= self.reach).all(), "box: a corner outside the table (a negative index would wrap)"
        at = tuple(np.moveaxis(c + self.reach, -1, 0))
        new = np.unique(c[self.level[at] == -2], axis=0)
        k = max(1, -(-len(new) // (self.n * CHUNKS)))
        parts = [new[i : i + k] for i in range(0, len(new), k)]
        for part, (got, checks) in zip(
            parts, self.ex.map(_probe, [[tuple(int(v) * self.one for v in q) for q in p] for p in parts]), strict=True
        ):
            for q, (v, stop) in zip(part, got, strict=True):
                self.level[tuple(q + self.reach)] = v
                if stop is not None:
                    self.stop[tuple(int(x) for x in q)] = stop
            self.total += checks
        lv = self.level[at].astype(int)
        # box.enough at a base cell, bit for bit: close()'s h = 2^DEPTH·step/2 with step = 2·half/2^DEPTH is half
        # exactly (scalings by powers of two), and ldexp(e, v) is e·2**v
        r = need(self.half, self.axes, self.rho, self.arm) * COVER + (self.e if self.own else 0.0)
        closed = np.where(lv >= 0, np.ldexp(self.e, np.maximum(lv, 0)), 0.0).min(axis=1) >= r
        low = lv < self.least
        out, jobs = [], []
        for i, lo in enumerate(cells):
            if closed[i]:
                out.append((True, 1, None))
            elif low[i].any():  # fails at its corners: the face stops here, the cells after it are not asked
                q = c[i, int(np.argmax(low[i]))]
                at = pose_of(self.home, self.idx, self.step, q * self.one, self.c)
                out.append((False, 0, why(self.stop[tuple(int(x) for x in q)], at)))
                break
            else:
                out.append(len(jobs))
                jobs.append(
                    (
                        tuple(lo),
                        [(tuple(int(v) * self.one for v in q), int(x)) for q, x in zip(c[i], lv[i], strict=True)],
                    )
                )
        # the cells to refine go out in blocks of neighbours (BLOCK base cells a side): a worker's memo then
        # holds the sub-nodes they share
        order = sorted(range(len(jobs)), key=lambda j: (tuple(v // BLOCK for v in jobs[j][0]), jobs[j][0]))
        k = max(1, -(-len(order) // (self.n * CHUNKS)))
        groups = [order[i : i + k] for i in range(0, len(order), k)]
        refined: list = [None] * len(jobs)
        for g, (got, checks) in zip(groups, self.ex.map(_refine, [[jobs[j] for j in g] for g in groups]), strict=True):
            for j, r in zip(g, got, strict=True):
                refined[j] = r
            self.total += checks
        self.log(f"box: {len(cells)} cells, {len(new)} nodes, {len(jobs)} refined, {time.time() - t0:.0f} s")
        res = [refined[x] if isinstance(x, int) else x for x in out]
        return res[: next((i + 1 for i, r in enumerate(res) if not r[0]), len(res))]

    def checks(self) -> int:
        return self.total


def load(path: Path = ASSET) -> dict:
    """box JSON, refused if its motion space is not the assets' now."""
    from space.runtime import current_signature

    data = json.loads(path.read_text())
    if data["signature"] != current_signature():
        raise RuntimeError(
            f"{path.name} is of another motion space ({data['signature']} vs {current_signature()}): run `uv run python -m space.boxrun`"
        )
    return data


def pivot_height(arg: str, ms: dict) -> float:
    """--pivot's c_z (mm): a number, or a ball's pivot as motion_space JSON home.balance recorded it."""
    try:
        return float(arg)
    except ValueError:
        balls = (ms["home"].get("balance") or {}).get("balls", {})
        if arg not in balls:
            raise SystemExit(f"--pivot {arg}: neither mm nor a ball of home.balance ({sorted(balls)})") from None
        return float(balls[arg]["pivot"])


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--axes", default="x,y,z,roll,pitch")
    ap.add_argument("--limit", default=",".join(f"{v:g}" for v in LIMIT))
    ap.add_argument("--cover", action="store_true", help="every pose inside a certified ball (default: its own ball)")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--pivot", default=None, help="c_z (mm) or a ball's name: the pivot frame (default: the pose box)")
    ap.add_argument("--out", type=Path, default=None, help=f"default {ASSET.name}; with --pivot {PIVOT_ASSET.name}")
    a = ap.parse_args(argv)
    a.out = a.out or (ASSET if a.pivot is None else PIVOT_ASSET)
    axes, limit = a.axes.split(","), [float(v) for v in a.limit.split(",")]
    if not set(axes) <= set(AXES) or len(set(axes)) != len(axes) or len(limit) != len(axes):
        ap.error(f"--axes {a.axes} / --limit {a.limit}: distinct axes of {AXES}, one limit each")
    n = workers() if a.workers is None else a.workers
    from space.runtime import server

    srv, t0 = server(), time.time()
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    if ms["signature"] != srv.signature:
        raise SystemExit(
            f"motion_space.json is of another motion space ({ms['signature']} vs {srv.signature}): run `npm run space`"
        )
    home, own, err = ms["home"]["pose"], not a.cover, srv.space.err
    if err is None:
        raise SystemExit("box: the motion space has no error ball (the cover needs it): run `npm run space`")
    pivot = None if a.pivot is None else [0.0, 0.0, pivot_height(a.pivot, ms)]
    with procpool.pool(n, initializer=_start, initargs=(srv.signature, home, axes, own, pivot)) as ex:
        box = certify_box(
            srv.space,
            home,
            axes,
            limit,
            own,
            Pool(ex, n, axes, home, limit, err["e"], err["rho"], own, pivot=pivot),
            pivot,
        )
    out = {
        "signature": srv.signature,
        "home": home,
        "err": dict(err),
        "wall": "fast",
        "ladder": LADDER,
        "depth": DEPTH,
        "limit": limit,
        **box,
        "seconds": round(time.time() - t0),
        "workers": n,
        "assumed": "balls above e (ladder 2e, 4e) rest on FORM fitted at e and audited at 2e, 4e "
        "(space/climbaudit.py), not proven: the same as the sliders' ranges",
    }
    durable.replace_file(
        a.out, json.dumps(out, indent=1, ensure_ascii=False).encode("utf-8"), fullsync=False
    )  # a build product
    for i, ax in enumerate(axes):
        print(
            f"{ax:6} {box['lo'][i]:+8.3f} … {box['hi'][i]:+8.3f}   -: {box['faces'][ax + '-']}   +: {box['faces'][ax + '+']}"
        )
    print(
        f"-> {a.out} ({box['frame']} frame, pivot {box['pivot']}): {box['nodes']} checks, {box['cells']} cells, {time.time() - t0:.0f} s ({n} workers)"
    )
    return out


if __name__ == "__main__":
    main()
