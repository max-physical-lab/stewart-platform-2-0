"""host/calrun/calmarks.py: the pose-hold frames cut into each pose's dwell (script time from the tape's script time 0), the corner
pixels averaged over the frames that saw each corner, the frame counts, and the frames outside every dwell left out."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calmarks
from host.calrun.calmarks import holds
from host.session.posehold import windows
from host.sense.marker import N_IDS, pad

POSES = [[0.0, 0.0, 2.0, 0.0, 0.0, 0.0], [3.0, -2.0, 1.0, 0.5, -0.5, 1.0]]


def test_each_dwell_gets_its_own_corners_and_counts():
    dwell, move, t0 = 1.0, 0.8, 10.0
    frame_t, frame_px = [], []
    for k, (a, b) in enumerate(windows(2, dwell, move)):
        for t in np.arange(t0 + a + 0.01, t0 + b, 0.1):
            px = pad(
                [k + 1, 5], [[100.0 + k, 50.0], [200.0 + k, 60.0]]
            )  # corner k+1 is pose k's, corner 5 the same in both
            frame_t.append(t)
            frame_px.append(px)
    frame_t.append(t0 + 0.2)  # a move frame: in no dwell
    frame_px.append(pad([0], [[9.0, 9.0]]))
    px, count = holds(frame_t, frame_px, t0, POSES, dwell, move)
    assert px.shape == (2, N_IDS, 2) and count.sum() == len(frame_t) - 1  # the move frame is in no dwell
    assert np.allclose(px[0, 1], [100.0, 50.0]) and np.allclose(px[1, 2], [101.0, 50.0])
    assert np.allclose(px[1, 5], [201.0, 60.0]) and np.isnan(px[0, 3]).all() and (count > 0).all()


def test_a_pose_with_no_frames_in_its_dwell_is_nan():
    px, count = holds([0.0], [pad([0], [[1.0, 2.0]])], 100.0, POSES, 1.0, 0.8)
    assert count.tolist() == [0, 0] and np.isnan(px).all()


@pytest.mark.parametrize("end", [None, {"ended": "stopped"}, {"ended": "stood still for 0.85 s in all"}])
def test_a_run_that_did_not_end_done_is_not_collected(end, monkeypatch, tmp_path):
    """Its poses are not when the windows say: the frames of a move would count as a dwell's."""
    header = {"meta": {"script_t0": 10.0, "routine": {"name": "legmap", "id": "x"}}}
    monkeypatch.setattr(calmarks._tape, "read", lambda tape: SimpleNamespace(header=header, end=end))
    with pytest.raises(ValueError, match="did not end done"):
        calmarks.collect_holds("run.tape", tmp_path / "holds.npz")
