"""RL's certified pose box (space/box.py) over processes, and its asset: web/assets/box.json, of the motion
space it was certified in (its spaceSignature: a consumer that finds another refuses it, `load`).

    uv run python -m space.boxrun [--axes x,y,z,roll,pitch] [--limit 25,25,25,12,12] [--cover] [--workers n]

Each worker keeps its own nodes (space/box.py Closer); a layer's base cells go out in contiguous chunks, so a
node two chunks share is checked twice (the verdict is the pose's: the same), and the box is the same for any
split."""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .box import AXES, DEPTH, Closer, certify_box
from .cores import workers
from .project import LADDER
from .scene import ASSETS

ASSET = ASSETS / "box.json"
CHUNKS = 4  # chunks per worker in a layer (the slowest chunk sets a layer's time)

_closer: Closer | None = None  # a worker process's own (coal holds the GIL, so not threads)


def _start(signature: str, home, axes, own) -> None:
    global _closer
    from twin.space import server

    srv = server()
    if srv.signature != signature:
        raise SystemExit(f"box: the workers' motion space is another ({srv.signature} vs {signature}): run `npm run space`")
    _closer = Closer(srv.space, home, axes, own)


def _run(cells):
    assert _closer is not None  # set by _start
    before = _closer.checks()
    return _closer(cells), _closer.checks() - before


class Pool:
    """certify_box's run over a process pool: base cells -> results in order, and the checks they cost."""

    def __init__(self, ex, n: int):
        self.ex, self.n, self.total = ex, n, 0

    def __call__(self, cells) -> list:
        k = max(1, -(-len(cells) // (self.n * CHUNKS)))
        out = []
        for got, checks in self.ex.map(_run, [cells[i:i + k] for i in range(0, len(cells), k)]):
            out += got
            self.total += checks
        return out

    def checks(self) -> int:
        return self.total


def load(path: Path = ASSET) -> dict:
    """box.json, refused if its motion space is not the assets' now."""
    from twin.space import current_signature

    data = json.loads(path.read_text())
    if data["signature"] != current_signature():
        raise RuntimeError(f"{path.name} is of another motion space ({data['signature']} vs {current_signature()}): "
                           "run `uv run python -m space.boxrun`")
    return data


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--axes", default="x,y,z,roll,pitch")
    ap.add_argument("--limit", default="25,25,25,12,12")
    ap.add_argument("--cover", action="store_true", help="every pose inside a certified ball (default: its own ball)")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", type=Path, default=ASSET)
    a = ap.parse_args(argv)
    axes, limit = a.axes.split(","), [float(v) for v in a.limit.split(",")]
    if not set(axes) <= set(AXES) or len(set(axes)) != len(axes) or len(limit) != len(axes):
        ap.error(f"--axes {a.axes} / --limit {a.limit}: distinct axes of {AXES}, one limit each")
    n = workers() if a.workers is None else a.workers
    from twin.space import server

    srv, t0 = server(), time.time()
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    if ms["signature"] != srv.signature:
        raise SystemExit(f"motion_space.json is of another motion space ({ms['signature']} vs {srv.signature}): "
                         "run `npm run space`")
    home, own = ms["home"]["pose"], not a.cover
    with ProcessPoolExecutor(n, mp.get_context("spawn"), initializer=_start,
                             initargs=(srv.signature, home, axes, own)) as ex:
        box = certify_box(srv.space, home, axes, limit, own, Pool(ex, n))
    out = {"signature": srv.signature, "home": home, "err": srv.space.err, "wall": "fast", "ladder": LADDER,
           "depth": DEPTH, "limit": limit, **box,
           "assumed": "balls above e (ladder 2e, 4e) rest on FORM fitted at e and audited at 2e, 4e "
                      "(space/climbaudit.py), not proven: the same as the sliders' ranges"}
    fd, tmp = tempfile.mkstemp(dir=a.out.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(out, indent=1, ensure_ascii=False))
        os.chmod(tmp, 0o644)
        os.replace(tmp, a.out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    for i, ax in enumerate(axes):
        print(f"{ax:6} {box['lo'][i]:+8.3f} … {box['hi'][i]:+8.3f}   -: {box['faces'][ax + '-']}   +: {box['faces'][ax + '+']}")
    print(f"-> {a.out}: {box['nodes']} checks, {box['cells']} cells, {time.time() - t0:.0f} s ({n} workers)")
    return out


if __name__ == "__main__":
    main()
