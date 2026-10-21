"""design/variant.py: the built design reads back; the motion space refuses a design collider."""

import pytest

from design.variant import current_design, design_scene
from space.scene import load_scene


def test_built_design_reads_back():
    scene = load_scene()
    d = current_design(scene.rig)
    s = design_scene(scene, d)
    assert s is not None
    assert abs(s.plate_radius - d["radius"]) < 1e-12 and s.rest == {}


def test_the_motion_space_refuses_a_design_collider():
    from types import SimpleNamespace
    from typing import Any

    from space.probe import Probe
    with pytest.raises(ValueError, match="rest transforms"):  # its bounds take a slot's transform as the mesh's
        stub: Any = SimpleNamespace(_moved=True)  # (not a Collider: only the flag matters)
        Probe(stub)
