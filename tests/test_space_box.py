"""space/box.py: a base cell's reach is the ball it asks, a box certified with each pose's own ball holds up to
the oracle (space/oracle.py: the real ball sampled, the full exact check) at poses inside it, the box does not
depend on how its work is split, and a face that meets the wall names what binds it."""

import numpy as np

from space import box
from space.oracle import Oracle
from space.project import LADDER
from space.space import FAST
from tests.built import home as built_home
from twin.space import server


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

    class Split:  # each layer in odd pieces, one cell at a time
        def __call__(self, cells):
            return [r for c in cells for r in one([c])]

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
