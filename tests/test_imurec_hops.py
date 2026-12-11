"""host/analysis/imurec.py --hops: hops are waypoints routines through the motions' own path (a run of at most HOP_RUN hops from home, within the hold span,
reproducible by seed); --pingpong alternates home and one other pose."""

import numpy as np

from host.analysis import imurec as IR
from host.routines.generators import waypoints as W
from host.session.posehold import MIN_MOVE


def _pts(run):
    return np.array([[r[a] for a in IR.AXIS_NAMES] for r in run[1]["points"]])


def test_walk_is_split_into_runs_bounded_and_reproducible():
    # (each run is HOP_RUN hops and a move back home: the next run starts there)
    runs = IR.hop_motions(100, seed=4)
    assert runs == IR.hop_motions(100, seed=4) and runs != IR.hop_motions(100, seed=5)
    assert [len(r[1]["points"]) for r in runs] == [41, 41, 21] and {r[0] for r in runs} == {"waypoints"}
    for run in runs:
        assert np.all(np.abs(_pts(run)) <= IR.HOLD_SPAN + 1e-9) and np.allclose(_pts(run)[-1], 0.0)
        assert all(r["move"] >= MIN_MOVE for r in run[1]["points"])
        assert IR.secs_of(*run) <= 120.0
        W.build(run[1])  # (the routine's own schema and builder accept it)


def test_pingpong_alternates_one_pose_and_home():
    pts = _pts(IR.hop_motions(10, seed=3, pingpong=True)[0])
    pts = pts[:-1]
    assert np.allclose(pts[1::2], 0.0) and np.allclose(pts[0::2], pts[0]) and not np.allclose(pts[0], 0.0)
