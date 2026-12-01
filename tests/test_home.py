"""twin/home.py must reproduce the host's home branch (space/tracked_platform.py)."""

import numpy as np

from twin.home import home_q


def test_home_q_matches_the_platforms(rig_json, platform_ik):
    want = np.array(platform_ik([])["homeQ"])
    py = np.array([home_q(g) for g in rig_json["legs"]])
    assert np.abs(py - want).max() < 1e-9
