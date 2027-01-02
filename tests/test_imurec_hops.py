"""host/analysis/imurec.py --hops: hops are waypoints routines through the motions' own path (a run of at most HOP_RUN hops from home, within the hold span,
reproducible by seed); --pingpong alternates home and one other pose."""

import numpy as np
from hwc.serve.routines.shape import MIN_MOVE

from host import routines
from host.analysis import imurec as IR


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
        routines.generators()["waypoints"].build(run[1])  # (the routine's own schema and builder accept it)


def test_pingpong_alternates_one_pose_and_home():
    pts = _pts(IR.hop_motions(10, seed=3, pingpong=True)[0])
    pts = pts[:-1]
    assert np.allclose(pts[1::2], 0.0) and np.allclose(pts[0::2], pts[0]) and not np.allclose(pts[0], 0.0)


def test_calibrate_is_three_hop_runs_with_the_board_off_the_camera(monkeypatch, capsys):
    """`calibrate` plans CALIBRATE_RUNS runs of HOP_RUN hops (the gate wants two runs), each a run of the same hop design `--hops` plans."""
    import json
    import sys

    monkeypatch.setattr(sys, "argv", ["imurec", "calibrate", "x", "--plan"])
    IR.main()
    plan = json.loads(capsys.readouterr().out)
    assert plan["holds"] == [] and len(plan["motions"]) == IR.CALIBRATE_RUNS
    assert [len(m[1]["points"]) for m in plan["motions"]] == [IR.HOP_RUN + 1] * IR.CALIBRATE_RUNS
    assert plan["motions"] == json.loads(json.dumps(IR.hop_motions(IR.CALIBRATE_RUNS * IR.HOP_RUN, 1)))
