"""The visual meshes (stewart XML's class "visual", group 2: every part's shape
as the CAD has it) left out of the plant's model.

They are 97 % of the model's mesh faces (1.33M of 1.37M) and ~870 MB of every
plant (model, compile, MuJoCo's asset cache), yet the physics never touches
them (contype 0, inertias explicit: inertiafromgeom false). So the plant's
model is built without them (`strip`); the camera's sightline casts against
the physics model's own geoms (plant/sightline.py); the one thing that still
needs them, the table's height (the lowest point of the world body's geoms),
is computed once a model (`world_lowest`, in plant/model.py's compile).

Same bits: a body's pose comes from the same compiled tree and qpos
(tests/test_visual.py)."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import mujoco

VISUAL = 2  # the visual meshes' geom group (twin/mjcf.py class "visual")


def _visual(g) -> bool:
    return g.type == mujoco.mjtGeom.mjGEOM_MESH and g.group == VISUAL


def _drop(spec: mujoco.MjSpec, gone: list, names_geoms: bool) -> None:
    """Delete these geoms and the meshes no geom left uses (and, names_geoms, what names a geom)."""
    for el in [
        *(spec.pairs if names_geoms else ()),
        *(spec.excludes if names_geoms else ()),
        *(spec.sensors if names_geoms else ()),
        *gone,
    ]:
        spec.delete(el)
    used = {g.meshname for g in spec.geoms if g.type == mujoco.mjtGeom.mjGEOM_MESH}
    for m in [m for m in spec.meshes if m.name not in used]:
        spec.delete(m)


def strip(spec: mujoco.MjSpec) -> None:
    """Delete the visual meshes from `spec` (the same bodies and joints stay: the same qpos)."""
    _drop(spec, [g for g in spec.geoms if _visual(g)], names_geoms=False)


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
