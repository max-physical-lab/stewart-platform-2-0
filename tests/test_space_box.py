"""space/box.py: a base cell's reach is the ball it asks, a box certified with each pose's own ball holds up to
the oracle (space/oracle.py: the real ball sampled, the full exact check) at poses inside it, the box does not
depend on how its work is split, and a face that meets the wall names what binds it."""

from typing import cast

import numpy as np

from space import box
from space.oracle import Oracle
from space.project import LADDER
from space.space import FAST
from tests.built import home as built_home
from space.runtime import server


def test_a_base_cell_reaches_its_ball():
    for axes in (box.AXES[:5], box.AXES, ("z",), ("roll", "yaw")):
        for own in (False, True):
            h = box.base(axes, 1.5, 150, own)
            r = 1.5 * 2 ** LADDER - (1.5 if own else 0)
            assert box.need(h, axes, 150) * box.COVER <= r and box.need(h, axes, 150) > r * (1 - 1e-6)


def test_a_box_holds_to_the_oracle_and_is_its_own_whatever_the_split():
    sp, home = server().space, np.asarray(built_home(), float)
    axes, limit = ("x", "z", "pitch"), (8, 8, 2.5)
    whole = box.certify_box(sp, home, axes, limit)
    one = box.Closer(sp, home, axes, True)

    class Split:  # each layer in odd pieces, one cell at a time, to the first failing one
        def __call__(self, cells):
            out = []
            for c in cells:
                out += one([c])
                if not out[-1][0]:
                    break
            return out

        def checks(self):
            return one.checks()

    split = box.certify_box(sp, home, axes, limit, run=Split())
    assert {k: whole[k] for k in ("lo", "hi", "faces")} == {k: split[k] for k in ("lo", "hi", "faces")}
    assert all(v == "limit" for v in whole["faces"].values()), whole["faces"]
    oracle, rng, P, idx = Oracle(), np.random.default_rng(4), sp.platform(), [0, 2, 4]
    assert sp.check(P, home, FAST)["stop"] is None
    s0 = P.save()
    for _ in range(6):
        x = home.copy()
        x[idx] += rng.uniform(whole["lo"], whole["hi"])
        P.restore(s0)
        assert P.solve(x).ok
        bad, _, _ = oracle.at(P, n=6)
        assert bad is None, (x, bad)


def test_a_face_at_the_wall_names_its_stop():
    sp, home = server().space, np.asarray(built_home(), float)
    r = box.certify_box(sp, home, ("z",), (200,))
    assert r["faces"]["z-"] != "limit" and r["faces"]["z+"] != "limit", r
    assert -200 < r["lo"][0] < 0 < r["hi"][0] < 200


class _Stub:
    """Nodes for close(): every node at level `top`, but those `bad` says."""

    def __init__(self, axes, own, top, bad=lambda key: False):
        self.step, self.least = 2 * box.base(axes, 1.5, 150, own) / 2 ** box.DEPTH, 1 if own else 0
        self.top, self.bad, self.seen = top, bad, set()

    def level(self, key):
        self.seen.add(key)
        return -1 if self.bad(key) else self.top


def _close(stub, *a):
    return box.close(cast(box.Nodes, stub), *a)


def test_a_cell_closes_splits_or_fails_as_its_corners_allow():
    axes, one = ("x", "pitch"), 2 ** box.DEPTH
    for own in (False, True):
        assert _close(_Stub(axes, own, LADDER), (0, 0), axes, 1.5, 150, own)[:2] == (True, 1)
        ok, cells, _ = _close(_Stub(axes, own, LADDER - 1), (0, 0), axes, 1.5, 150, own)  # half the ball: splits
        assert ok and cells > 1
        ok, _, key = _close(_Stub(axes, own, LADDER, lambda k: k == (one, one)), (0, 0), axes, 1.5, 150, own)
        assert not ok and key == (one, one)  # a corner below the least ball fails its cell at once
    ok, _, key = _close(_Stub(axes, False, 0), (0, 0), axes, 1.5, 150, False)  # e only: down to DEPTH
    assert ok
    ok, _, key = _close(_Stub(axes, True, 1), (0, 0), axes, 1.5, 150, True)  # own at 2e: the cells ask > e
    assert ok


def test_a_face_stops_at_its_wall_while_the_others_grow():
    sp, home = server().space, np.asarray(built_home(), float)
    r = box.certify_box(sp, home, ("z", "pitch"), (200, 5), own=False)
    assert r["faces"]["pitch-"] == r["faces"]["pitch+"] == "limit", r["faces"]
    assert "limit" not in (r["faces"]["z-"], r["faces"]["z+"]), r["faces"]
    assert r["hi"][1] <= 5 and -5 <= r["lo"][1]


def test_the_pool_gives_the_serial_box():
    """space/boxrun.py's Pool (nodes out in chunks, cells closed in the parent, the rest refined in the
    workers) gives certify_box's serial box: lo, hi, cells and every face's stop, at a wall too."""
    from space import boxrun

    sp, home = server().space, np.asarray(built_home(), float)
    assert sp.err is not None

    class Inline:
        def map(self, f, items):
            return list(map(f, items))

    logs: list[str] = []
    try:
        for axes, limit, own in ((("x", "z", "pitch"), (8, 8, 2.5), True), (("z", "pitch"), (200, 5), False)):
            serial = box.certify_box(sp, home, axes, limit, own)
            boxrun._closer = box.Closer(sp, home, axes, own)
            pool = boxrun.Pool(Inline(), 3, axes, home, limit, sp.err["e"], sp.err["rho"], own, log=logs.append)
            pooled = box.certify_box(sp, home, axes, limit, own, pool)
            keys = ("lo", "hi", "faces", "cells")
            assert {k: serial[k] for k in keys} == {k: pooled[k] for k in keys}, (axes, serial, pooled)
    finally:
        boxrun._closer = None
    assert any(" 0 refined" not in m for m in logs), logs  # the refine path ran


def test_boxrun_writes_its_asset(tmp_path):
    """space/boxrun.py main end to end on one axis: the box.json it writes loads (the write came after a 1.7 h run
    and failed on a mappingproxy, 2026-10-21; nothing had run main whole before)."""
    import json

    from space import boxrun

    out = tmp_path / "box.json"
    got = boxrun.main(["--axes", "z", "--limit", "20", "--workers", "1", "--out", str(out)])
    data = json.loads(out.read_text())
    assert data["lo"] == got["lo"] and data["hi"] == got["hi"] and data["err"]["e"] > 0
    assert data["lo"][0] < 0 < data["hi"][0]
