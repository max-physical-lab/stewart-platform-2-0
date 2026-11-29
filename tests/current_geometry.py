"""The platform model the tests run on: the CURRENT geometry, never the local web/assets (a stale checkout's pair: an older build that closes
its own loops and would pass tests the real machine would not). SP2_CURRENT_ASSETS names a directory with rig.json, stewart.xml and meshes/.

Two checks, both failing (not skipping) when they do not hold:
  ① pair consistency: the rig and the stewart.xml close together: the loop residual at home and at pose 0 is under LOOP_TOL_MM (a mixed
     pair, e.g. felix's rig with an older stewart.xml, leaves 1–15 mm per leg: doc 16 §7.2, X64).
  ② freshness: not yet checked here; the cloud lane's tools/assets-fresh (X64) will be the check, and until it lands ① is what there is.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
import pytest

LOOP_TOL_MM = 0.01  # the closed pairs measured zero; anything near a millimetre is a mixed pair
HOME = np.array([0.0, 0.0, 32.5, 0.0, 0.0, 0.0])  # the motion space's home (motion_space.json)


@lru_cache(maxsize=1)
def current_platform():
    """(rig dict, stewart.xml path) of the current geometry; pytest.fail if unset or not a consistent pair."""
    root = os.environ.get("SP2_CURRENT_ASSETS")
    if not root:
        pytest.fail("SP2_CURRENT_ASSETS is unset: the platform tests need the current geometry (felix's web/assets: rig.json, stewart.xml, "
                    "meshes/). A skip would read as a pass; this fails on purpose.")
    rig_p, xml_p = Path(root) / "rig.json", Path(root) / "stewart.xml"
    if not (rig_p.exists() and xml_p.exists()):
        pytest.fail(f"SP2_CURRENT_ASSETS={root}: rig.json and stewart.xml must both be there")
    rig = json.loads(rig_p.read_text())
    from host.dynamics import Dynamics, ReachBoundary  # noqa: PLC0415 — the model (MuJoCo) is read only when a test needs it

    dyn = Dynamics(rig, xml=xml_p)
    for pose in (HOME, np.zeros(6)):
        try:
            dyn.place(pose)
        except ReachBoundary as e:
            pytest.fail(f"SP2_CURRENT_ASSETS={root}: the pair does not close at {list(pose)} ({e}): a mixed or stale pair (doc 16 §7.2)")
        r, _ = dyn._loops()
        resid = float(np.abs(r.reshape(6, 6)[:, :3]).max() * 1e3)
        if resid > LOOP_TOL_MM:
            pytest.fail(f"SP2_CURRENT_ASSETS={root}: loop residual {resid:.3f} mm at {list(pose)} (tol {LOOP_TOL_MM} mm): the rig and "
                        "stewart.xml are not one build")
    return rig, xml_p
