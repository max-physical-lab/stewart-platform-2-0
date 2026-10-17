"""twin/home.py must reproduce the viewer's home branch (web/kin)."""

import numpy as np

from twin.home import home_q


def test_home_q_matches_web_kin(rig_json, web_ik):
    js = np.array(web_ik([])["homeQ"])
    py = np.array([home_q(g) for g in rig_json["legs"]])
    assert np.abs(py - js).max() < 1e-9
