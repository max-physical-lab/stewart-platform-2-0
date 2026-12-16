"""The meshes' tessellation tolerances, apart from the OCCT code that uses
them (twin/glb.py, twin/deflection.py): space/ reads them without importing OCP."""

CHORD = 0.1  # mm: the render meshes' (model GLB, the MJCF's) requested chord error (relative=False)
CERT = 0.05  # mm: the certificate meshes' requested chord error (collision.npz cV, cF: the probe's fast
# hulls and trees, space/drift.py); finer is a smaller eps, a FAST wall nearer the collision meshes'
COLLIDE = 0.08  # mm: the collision meshes' (collision.npz, space/) first requested chord error: each part is
# tessellated again at half of it until its measured slack is within SLACK_MAX (per part: twin/deflection.py)
SLACK_MAX = 0.04  # mm: the most a collision triangle may lie from the true surface it stands for, measured
# (twin/deflection.py: B-spline faces exceed the requested deflection; a part past it is tessellated finer,
# the build refuses one still past it): the clearance margin's slack (space/collide.py SLACK)

GENERATOR = [
    "twin/deflection.py",
    "twin/nbcover.py",
    "twin/nbpieces.py",
    "twin/tessellation.py",
]  # the code that decides the
# meshes (source/'s caching and import plumbing does not: a change there leaves them as they are); their stamp
# is of the code's syntax tree without docstrings and annotations (source/closure.py code_fingerprint)


def collision_stamp(glb) -> str:
    """What a current collision.npz carries: its build's model GLB, the code that
    made it and OCCT's version (the mesher), without importing OCP.

    The GLB is hashed as a stream (hashlib.file_digest: a fixed buffer, the file's every byte): the digest is the
    one of the whole bytes, so the stamp proves what it proved when the file was read whole, a changed byte
    anywhere in the mesh still refuses. Read whole, the 37 MB stayed in every engine process (malloc keeps the
    freed block: +38 MB footprint each, #410)."""
    import hashlib
    from importlib.metadata import version

    from source.closure import code_fingerprint  # lazy: importing source installs its recorder

    with open(glb, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()[:16]
    return f"{digest}-{code_fingerprint(GENERATOR)}-{version('cadquery-ocp-novtk')}"


STALE_STAMP = "{name} is stale (another build of model.glb, or its generator changed): npm run build, or (meshes unchanged) uv run python -m twin.restamp"


def stamp_problem(npz) -> str | None:
    """The one judgement of a collision.npz's stamp, asked by the session open (space/scene.py, which refuses with this text) and by the
    deploy's asset check (source/assetsfresh.py): None when it carries the stamp of the GLB beside it and of this code, else the refusal.
    Reads only the stamp member of the file (an npz loads lazily)."""
    from pathlib import Path

    import numpy as np

    path = Path(npz)
    with np.load(path) as z:
        got = str(z["stamp"]) if "stamp" in z.files else None
    return None if got == collision_stamp(path.parent / "model.glb") else STALE_STAMP.format(name=path.name)


KEYED = ("ids", "voff", "foff", "V", "F", "S", "cvoff", "cfoff", "cV", "cF", "eps")


def content_key(a: dict) -> str:
    """What the space's tables are keyed to (space/scene.py mesh_key): the parts'
    meshes, their slack and their certificates (the fast wall stops on those:
    twin/deflection.py collision_arrays), not the winding (no clearance depends
    on it) nor the stamp."""
    import hashlib

    h = hashlib.sha256()
    for k in KEYED:
        h.update(k.encode() + str(a[k].dtype).encode() + a[k].tobytes())
    return h.hexdigest()[:16]
