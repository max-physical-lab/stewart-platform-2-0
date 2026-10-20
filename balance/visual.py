"""The visual meshes (stewart.xml's class "visual", group 2: every part's shape
as the CAD has it) apart from the physics model.

They are 97 % of the model's mesh faces (1.33M of 1.37M) and ~870 MB of every
plant (model, compile, MuJoCo's asset cache), yet the physics never touches
them (contype 0, inertias explicit: inertiafromgeom false). Two things read
them: the camera's sightline (balance/camera.py: mj_ray against the legs and
mounts) and the table's height (the lowest point of the world body's geoms).
So the plant's model is built without them (`split`), the sightline casts
against a model of its own (`Visual`: the same bodies and joints, only these
meshes, compiled on its first ray: a process without a camera never builds
it), and the table's height is computed once a process (`world_lowest`).

Same bits: a body's pose comes from the same compiled tree and qpos, a mesh's
vertices and frame from the same mesh processing, and the ray against each
geom does not depend on the others (tests/test_visual.py)."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import mujoco
import numpy as np

VISUAL = 2  # the visual meshes' geom group (twin/mjcf.py class "visual")


def _visual(g) -> bool:
    return g.type == mujoco.mjtGeom.mjGEOM_MESH and g.group == VISUAL


def _drop(spec: mujoco.MjSpec, gone: list, names_geoms: bool) -> None:
    """Delete these geoms and the meshes no geom left uses (and, names_geoms, what names a geom)."""
    for el in [*(spec.pairs if names_geoms else ()), *(spec.excludes if names_geoms else ()),
               *(spec.sensors if names_geoms else ()), *gone]:
        spec.delete(el)
    used = {g.meshname for g in spec.geoms if g.type == mujoco.mjtGeom.mjGEOM_MESH}
    for m in [m for m in spec.meshes if m.name not in used]:
        spec.delete(m)


def split(spec: mujoco.MjSpec) -> mujoco.MjSpec:
    """The visual meshes' own spec (the same bodies and joints: the same qpos), and `spec` without them."""
    visual = spec.copy()
    _drop(visual, [g for g in visual.geoms if not _visual(g)], names_geoms=True)
    _drop(spec, [g for g in spec.geoms if _visual(g)], names_geoms=False)
    return visual


@cache
def _lowest(xml: str, stamp: tuple) -> float:
    from .ballworld import lowest  # noqa: PLC0415 — ballworld imports this module's users

    spec = mujoco.MjSpec.from_file(xml)
    _drop(spec, [g for g in spec.geoms if g.parent.name != "world"], names_geoms=True)
    return lowest(spec.compile())


def world_lowest(xml: Path) -> float:
    """balance/ballworld.py lowest() of the full model (every world-body geom: the frame's visual meshes
    with them), from a model of the world body's geoms alone; once a process and file version."""
    st = Path(xml).stat()
    return _lowest(str(xml), (st.st_mtime_ns, st.st_size))


class Visual:
    """The visual meshes posed like a plant's data: compiled on the first `at`, then one MjData."""

    spec: mujoco.MjSpec | None
    m: mujoco.MjModel | None
    d: mujoco.MjData | None
    clear: np.ndarray  # per geom: see-through (alpha < 1); set by the compile

    def __init__(self, spec: mujoco.MjSpec):
        self.spec, self.m, self.d = spec, None, None

    def _compile(self) -> tuple[mujoco.MjModel, mujoco.MjData]:
        m, d = self.m, self.d
        if m is None or d is None:
            assert self.spec is not None
            m = self.m = self.spec.compile()
            d, self.spec = mujoco.MjData(m), None
            self.d = d
            self.clear = m.geom_rgba[:, 3] < 1
        return m, d

    def __getstate__(self) -> dict:
        """A snapshot (host/snapshot.py) pickles the plant: an MjSpec does not pickle, its model does."""
        self._compile()
        return self.__dict__

    def at(self, d: mujoco.MjData) -> tuple[mujoco.MjModel, mujoco.MjData]:
        """(model, data) with every body where `d`'s qpos puts it (d's own kinematics: current)."""
        m, vd = self._compile()
        np.copyto(vd.qpos, d.qpos)
        mujoco.mj_kinematics(m, vd)
        return m, vd
