"""The meshes' tessellation tolerances, apart from the OCCT code that uses
them (twin/glb.py, twin/deflection.py): space/ reads them without importing OCP."""

CHORD = 0.1  # mm: the render meshes' (model.glb, the MJCF's) requested chord error (relative=False)
CERT = 0.05  # mm: the certificate meshes' requested chord error (collision.npz cV, cF: the probe's fast
# hulls and trees, space/drift.py); finer is a smaller eps, a FAST wall nearer the collision meshes'
COLLIDE = 0.08  # mm: the collision meshes' (collision.npz, space/) first requested chord error: each part is
# tessellated again at half of it until its measured slack is within SLACK_MAX (per part: twin/deflection.py)
SLACK_MAX = 0.04  # mm: the most a collision triangle may lie from the true surface it stands for, measured
# (twin/deflection.py: B-spline faces exceed the requested deflection; a part past it is tessellated finer,
# the build refuses one still past it): the clearance margin's slack (space/collide.py SLACK)

GENERATOR = ["twin/deflection.py", "twin/nbcover.py", "twin/nbpieces.py", "twin/tessellation.py"]  # the code that decides the
# meshes (source/'s caching and import plumbing does not: a change there leaves them as they are); their stamp
# is of the code's syntax tree without docstrings and annotations (source/closure.py code_fingerprint)


def collision_stamp(glb) -> str:
    """What a current collision.npz carries: its build's model.glb, the code that
    made it and OCCT's version (the mesher), without importing OCP."""
    import hashlib  # noqa: PLC0415
    from importlib.metadata import version  # noqa: PLC0415

    from source.closure import code_fingerprint  # noqa: PLC0415
    return f"{hashlib.sha256(glb.read_bytes()).hexdigest()[:16]}-{code_fingerprint(GENERATOR)}-{version('cadquery-ocp-novtk')}"


KEYED = ("ids", "voff", "foff", "V", "F", "S", "cvoff", "cfoff", "cV", "cF", "eps")


def content_key(a: dict) -> str:
    """What the space's tables are keyed to (space/scene.py mesh_key): the parts'
    meshes, their slack and their certificates (the fast wall stops on those:
    twin/deflection.py collision_arrays), not the winding (no clearance depends
    on it) nor the stamp."""
    import hashlib  # noqa: PLC0415
    h = hashlib.sha256()
    for k in KEYED:
        h.update(k.encode() + str(a[k].dtype).encode() + a[k].tobytes())
    return h.hexdigest()[:16]
