"""The visual meshes (stewart XML's class "visual", group 2: every part's shape
as the CAD has it) apart from the physics model.

They are 97 % of the model's mesh faces (1.33M of 1.37M) and ~870 MB of every
plant (model, compile, MuJoCo's asset cache), yet the physics never touches
them (contype 0, inertias explicit: inertiafromgeom false). Two things read
them: the camera's sightline (plant/sightline.py: mj_ray against the legs and
mounts) and the table's height (the lowest point of the world body's geoms).
So the plant's model is built without them (`split`), the sightline casts
against a model of its own (`Visual`: the same bodies and joints, only these
meshes, compiled with the plant's by plant/model.py and loaded on its first
ray: a process without a camera never loads it), and the table's height is
computed once a model (`world_lowest`, in that compile).

Same bits: a body's pose comes from the same compiled tree and qpos, a mesh's
vertices and frame from the same mesh processing, and the ray against each
geom does not depend on the others (tests/test_visual.py)."""

from __future__ import annotations

import os
import threading
from functools import cache
from typing import BinaryIO
from pathlib import Path

import mujoco
import numpy as np

VISUAL = 2  # the visual meshes' geom group (twin/mjcf.py class "visual")


def _visual(g) -> bool:
    return g.type == mujoco.mjtGeom.mjGEOM_MESH and g.group == VISUAL


def _drop(spec: mujoco.MjSpec, gone: list, names_geoms: bool) -> None:
    """Delete these geoms and the meshes no geom left uses (and, names_geoms, what names a geom)."""
    for el in [*(spec.pairs if names_geoms else ()), *(spec.excludes if names_geoms else ()), *(spec.sensors if names_geoms else ()), *gone]:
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
    from plant.ballworld import lowest  # lazy: defers numba/scipy (ballworld's), which this module does not load

    spec = mujoco.MjSpec.from_file(xml)
    _drop(spec, [g for g in spec.geoms if g.parent.name != "world"], names_geoms=True)
    return lowest(spec.compile())


def world_lowest(xml: Path) -> float:
    """plant/ballworld.py lowest() of the full model (every world-body geom: the frame's visual meshes
    with them), from a model of the world body's geoms alone; once a process and file version."""
    st = Path(xml).stat()
    return _lowest(str(xml), (st.st_mtime_ns, st.st_size))


class Visual:
    """The visual meshes posed like a plant's data: their model (a MuJoCo binary, plant/mjb.py) loaded on the first `at`, then one MjData."""

    path: Path
    m: mujoco.MjModel | None
    d: mujoco.MjData | None
    clear: np.ndarray  # per geom: see-through (alpha < 1); set by the load

    def __init__(self, path: Path):
        """The binary is opened now and read on the first ray: a set the cache drops meanwhile (plant/mjb.py gc) stays readable."""
        self.path, self.m, self.d = path, None, None
        self._lock = threading.Lock()  # one load, whichever thread casts the first ray
        self._file: BinaryIO | None = open(path, "rb")  # held open until the first ray reads it (closed then, or with this object)

    def _load(self) -> tuple[mujoco.MjModel, mujoco.MjData]:
        with self._lock:
            m, d = self.m, self.d
            if m is None or d is None:
                f = self._file if self._file is not None else open(self.path, "rb")  # (closed right below)
                try:
                    os.lseek(f.fileno(), 0, os.SEEK_SET)  # (a forked copy shares the descriptor's offset)
                    m = mujoco.MjModel.from_binary_path(f"/dev/fd/{f.fileno()}")  # (the open file, whatever its path now names)
                finally:
                    f.close()
                    self._file = None
                d = mujoco.MjData(m)
                self.clear = m.geom_rgba[:, 3] < 1
                self.m, self.d = m, d
            return m, d

    def __getstate__(self) -> dict:
        """A pickled plant carries the binary's path; its copy opens it and loads the model on its own first ray."""
        return {"path": self.path}

    def __setstate__(self, state: dict) -> None:
        self.__init__(state["path"])

    def at(self, d: mujoco.MjData) -> tuple[mujoco.MjModel, mujoco.MjData]:
        """(model, data) with every body where `d`'s qpos puts it (d's own kinematics: current)."""
        m, vd = self._load()
        np.copyto(vd.qpos, d.qpos)
        mujoco.mj_kinematics(m, vd)
        return m, vd
