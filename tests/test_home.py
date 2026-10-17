"""twin/home.py must reproduce the viewer's home branch (web/kin)."""

import json

import numpy as np

from assets import built, web_ik
from twin.home import forward, home_q


def test_home_q_matches_web_kin():
    rig = json.loads(built("rig.json").read_text())
    js = np.array(web_ik([])["homeQ"])
    py = np.array([home_q(g) for g in rig["legs"]])
    assert np.abs(py - js).max() < 1e-9
    for g, q in zip(rig["legs"], py):  # the mount lands on its bolted placement
        r, t = forward(g, q)[5]
        assert np.allclose(r, g["mount"]["R"], atol=1e-9)
        assert np.allclose(t, g["mount"]["t"], atol=1e-6)
