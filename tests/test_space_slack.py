"""A pair's slack (space/collide.py Collider.pslack) is its two parts'
measured slack (the farthest triangle of each, twin/deflection.py), at most
SLACK; a pair is decided at margin + it, and every report entry carries it
(the consumers compare through on_meshes(margin, slack))."""

import numpy as np

from space import collide
from space.collide import CLEAR, Collider, on_meshes
from space.platform import Platform
from space.scene import load_scene
from twin.tessellation import SLACK_MAX


def test_a_pairs_slack_is_its_parts_measured_and_reports_carry_it():
    scene = load_scene()
    C, P = Collider(scene), Platform(scene.rig)
    s = np.array([float(scene.meshes[p["id"]].S.max()) for p in C.parts])
    assert np.allclose([p["slack"] for p in C.parts], np.minimum(s, SLACK_MAX))
    want = np.minimum(s[C.I] + s[C.K], collide.SLACK)
    assert np.array_equal(C.pslack, want) and (want <= collide.SLACK).all()
    assert np.median(want) < collide.SLACK / 2  # most pairs are far under the flat bound
    B = C.bases(CLEAR)
    assert (B[C.is_self] == 0).all() and np.array_equal(B[~C.is_self], CLEAR + want[~C.is_self])
    rep = C.check(C.placement.pose_state(P.solve(np.zeros(6))), CLEAR)
    pair_of = {(C.names[i], C.names[k]): n for n, (i, k, *_) in enumerate(C.pairs)}
    for r in rep["near"]:
        n = pair_of[(r["a"], r["b"])]
        assert r["slack"] == float(C.pslack[n]) and r["d"] < on_meshes(CLEAR, r["slack"])
    assert on_meshes(CLEAR) == CLEAR + collide.SLACK  # no slack given: the most
