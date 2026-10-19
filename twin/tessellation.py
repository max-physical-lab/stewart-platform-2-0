"""The meshes' tessellation tolerances, apart from the OCCT code that uses
them (twin/glb.py, twin/deflection.py): space/ reads them without importing OCP."""

CHORD = 0.1  # mm: the render meshes' (model.glb, the MJCF's) requested chord error (relative=False)
COLLIDE = 0.01  # mm: the collision meshes' (collision.npz, space/) requested chord error
SLACK_MAX = 0.04  # mm: the most a collision triangle may lie from the true surface it stands for, measured
# (twin/deflection.py: B-spline faces exceed the requested deflection; a part past it is tessellated finer,
# the build refuses one still past it): the clearance margin's slack (space/collide.py SLACK)

GENERATOR = "twin/deflection.py"  # what collision.npz is made by: it and every repo module it imports


def collision_stamp(glb) -> str:
    """What a current collision.npz carries: its build's model.glb, the code that
    made it and OCCT's version (the mesher), without importing OCP."""
    import hashlib  # noqa: PLC0415
    from importlib.metadata import version  # noqa: PLC0415

    from source.closure import fingerprint, imports  # noqa: PLC0415
    code = fingerprint(sorted(imports([GENERATOR])))
    return f"{hashlib.sha256(glb.read_bytes()).hexdigest()[:16]}-{code}-{version('cadquery-ocp-novtk')}"
