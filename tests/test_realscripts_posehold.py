"""The hub's script path takes pose-hold beside excite: the run's numbers are read from the command, the script is built from
them the same way in the hub and in the certify worker, and a pose-hold's bad numbers are refused with the reason."""

import pytest

from host.served import realscripts as RS
from host.session.posehold import windows

POSES = [[0.0, 0.0, 2.0, 0.0, 0.0, 0.0], [3.0, -2.0, 1.0, 0.5, -0.5, 1.0]]


def test_both_script_names_are_known_and_excite_is_unchanged():
    assert RS.KNOWN == (*RS.REGISTRY, RS.POSE_HOLD, RS.ROUTINE) and RS.KNOWN[0] == "excite"  # the served scripts (ea41ee99: wave, brown, chirp too)
    p = RS.params_for("excite", {"scale": 0.25, "secs": 6.0, "taper": 1.0})
    assert p == {"scale": 0.25, "secs": 6.0, "taper": 1.0, "vmax": 0.0}  # vmax 0: Excite keeps its own speed (ea41ee99)
    assert RS.build("excite", p).duration == pytest.approx(6.0)


def test_a_pose_hold_is_built_from_its_numbers_and_ends_on_the_last_pose():
    p = RS.params_for(RS.POSE_HOLD, {"poses": POSES, "dwell": 1.0, "move": 0.8})
    assert p == {"poses": POSES, "dwell": 1.0, "move": 0.8}
    s = RS.build(RS.POSE_HOLD, p)
    assert s.duration == pytest.approx(2 * 1.8)
    assert s.trajectory(s.duration)[2] == pytest.approx(1.0)
    assert len(windows(2, 1.0, 0.8)) == 2


def test_a_pose_hold_without_poses_or_with_bad_numbers_is_refused():
    with pytest.raises(ValueError, match="pose-hold"):
        RS.params_for(RS.POSE_HOLD, {"dwell": 1.0, "move": 1.0})
    with pytest.raises(ValueError, match="pose-hold"):
        RS.params_for(RS.POSE_HOLD, {"poses": [["a"] * 6], "dwell": 1.0, "move": 1.0})
    with pytest.raises(ValueError, match="move"):
        RS.build(RS.POSE_HOLD, RS.params_for(RS.POSE_HOLD, {"poses": POSES, "dwell": 1.0, "move": 0.1}))
