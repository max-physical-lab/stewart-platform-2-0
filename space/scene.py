"""The built twin (web/assets) for the motion space: every colliding part's
collision mesh in CAD coordinates with each triangle's slack and a coarser
certificate mesh (collision.npz, twin/deflection.py: finer than the page's,
float64 from OCCT; the enclosed parts, collide: false, have none: no question asks
of them), mapped read-only from one copy per machine (source/arrays.py), catalog JSON
and rig JSON. MESHES = "render" reads the page's meshes instead (model GLB:
one node per part named by its id, no node transforms; float32 as three
reads them, no slack recorded): the mass model's meshes (tests/jsfixture.py).
"""

from __future__ import annotations

import hashlib
import io
import json
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from core.rig import rig_of

from core.paths import ASSETS
from source.arrays import shared

_TYPES = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}
_SIZE = {"SCALAR": 1, "VEC3": 3}


@dataclass(frozen=True)
class Mesh:
    V: np.ndarray  # n×3 float64 (mm, CAD)
    F: np.ndarray  # m×3 int64 vertex indices
    S: np.ndarray | None = None  # m: how far each triangle may lie from the true surface (mm); None: unrecorded
    cert: tuple | None = None  # (V, F, eps): a coarser mesh within eps of this one (space/drift.py's fast certificates)


@dataclass(frozen=True)
class Scene:
    meshes: dict  # part id -> Mesh
    catalog: dict
    rig: dict
    rest: dict | None = None  # part id -> (R 3×3, t 3): a rigid move of its mesh into CAD (design variants)
    render: bool = False  # the page's meshes (chords up to 0.112 mm, no slack recorded): decided only at SLACK 0


def _accessor(gltf: dict, binary: memoryview, k: int) -> np.ndarray:
    a = gltf["accessors"][k]
    view = gltf["bufferViews"][a["bufferView"]]
    dtype, width = np.dtype(_TYPES[a["componentType"]]), _SIZE[a["type"]]
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = view.get("byteStride", dtype.itemsize * width)
    raw = np.frombuffer(binary, np.uint8, count=(a["count"] - 1) * stride + dtype.itemsize * width, offset=start)
    rows = np.lib.stride_tricks.as_strided(raw, (a["count"], dtype.itemsize * width), (stride, 1))
    return (
        np.ascontiguousarray(rows).view(dtype).reshape(a["count"], width)
        if width > 1
        else np.ascontiguousarray(rows).view(dtype).ravel()
    )


def load_glb(path: Path) -> dict:
    """part id -> Mesh, for every mesh node of a GLB written by twin/glb.py."""
    data = path.read_bytes()
    magic, _, _ = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:
        raise ValueError(f"{path}: not a GLB")
    n = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + n])
    binary = memoryview(data)[20 + n + 8 :]
    out = {}
    for node in gltf["nodes"]:
        if "mesh" not in node:
            continue
        if any(k in node for k in ("matrix", "translation", "rotation", "scale")):
            raise ValueError(f"mesh {node['name']} has a node transform")  # CAD coordinates only
        prims = gltf["meshes"][node["mesh"]]["primitives"]
        if len(prims) != 1 or prims[0].get("mode", 4) != 4:
            raise ValueError(f"mesh {node['name']}: want one triangle primitive")
        V = _accessor(gltf, binary, prims[0]["attributes"]["POSITION"]).astype(np.float64)
        idx = prims[0].get("indices")
        F = _accessor(gltf, binary, idx).astype(np.int64) if idx is not None else np.arange(len(V))
        out[node["name"]] = Mesh(V, F.reshape(-1, 3))
    return out


def stamp(assets: Path = ASSETS) -> tuple:
    """The build products as they are now (each entry's name and mtime): any
    rebuild changes it, so a reader built from them knows it is stale (npm run
    build swaps in a new meshes/ directory, constrain/envelope/contacts replace
    files, limits/space/servo rewrite them in place: each a new mtime)."""
    if not assets.is_dir():
        return ()
    return tuple(sorted((e.name, e.stat().st_mtime_ns) for e in assets.iterdir()))


MESHES = "collision"  # or "render" (the page's: the mass model's, tests/jsfixture.py)


def home_pose(assets: Path = ASSETS) -> np.ndarray:
    """The home pose (mm, deg) the built motion space defines: motion_space JSON home.pose."""
    return np.array(json.loads((Path(assets) / "motion_space.json").read_text())["home"]["pose"], float)


def load_collision(path: Path) -> dict:
    """part id -> Mesh with its slacks, every triangle facing out of its part (the
    reversed faces' turned), from collision.npz (twin/deflection.py write_collision);
    refused if another build or another generator made it (twin/tessellation.py collision_stamp)."""
    return _meshes(_collision_arrays(path))


def mapped_collision(path: Path) -> dict:
    """load_collision's meshes, mapped read-only from one copy on this machine (source/arrays.py): every process of a hub reads
    the same ~70 MB, named by the file's bytes and the stamp it must carry (a stale file is refused as load_collision refuses it).
    The build checks it read the bytes and the stamp the name was made of (a rebuild in between: refused, not stored under it)."""
    digest = _digest(path)
    want = _stamp(path)
    named = [np.frombuffer(digest, np.uint8), np.frombuffer(want.encode(), np.uint8)]
    return _meshes(shared("collision-meshes", __file__, named, lambda: _collision_arrays(path, want, digest)))


def _stamp(path: Path) -> str:
    """The stamp a current collision.npz carries (twin/tessellation.py collision_stamp of the GLB beside it)."""
    from twin.tessellation import collision_stamp  # lazy: source.closure installs its recorder at import

    return collision_stamp(path.parent / "model.glb")


def _digest(path: Path) -> bytes:
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").digest()
    except FileNotFoundError:
        raise FileNotFoundError(f"no {path.name} in {path.parent}: npm run build") from None


def _collision_arrays(path: Path, want: str | None = None, digest: bytes | None = None) -> tuple:
    """collision.npz's checked arrays, the reversed faces turned: (ids, voff, foff, V, F, S, cvoff, cfoff, cV, cF, eps). want: the
    stamp it must carry (_stamp by default); digest: the bytes it must be (a file changed since: refused)."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise FileNotFoundError(f"no {path.name} in {path.parent}: npm run build") from None
    if digest is not None and hashlib.sha256(data).digest() != digest:
        raise ValueError(f"{path.name} changed while it was read (a build running?): ask again")
    with np.load(io.BytesIO(data)) as z:
        if "stamp" not in z.files or str(z["stamp"]) != (want if want is not None else _stamp(path)):
            from twin.tessellation import (
                STALE_STAMP,
            )  # lazy: source.closure installs its recorder at import (as _stamp)

            raise ValueError(STALE_STAMP.format(name=path.name))
        if "reversed" not in z.files or "eps" not in z.files:
            raise ValueError(f"{path.name} predates its winding or certificates: npm run build")
        F = z["F"].copy()
        F[z["reversed"]] = F[z["reversed"]][:, [0, 2, 1]]
        return tuple(
            F if k == "F" else z[k] for k in ("ids", "voff", "foff", "V", "F", "S", "cvoff", "cfoff", "cV", "cF", "eps")
        )


def _meshes(a: tuple) -> dict:
    """_collision_arrays' arrays -> part id -> Mesh (views: a part's arrays are slices of the file's)."""
    ids, voff, foff, V, F, S, cvoff, cfoff, cV, cF, eps = a
    out = {}
    for n, pid in enumerate(ids):
        v, f, s = V[voff[n] : voff[n + 1]], F[foff[n] : foff[n + 1]], S[foff[n] : foff[n + 1]]
        c = (cV[cvoff[n] : cvoff[n + 1]], cF[cfoff[n] : cfoff[n + 1]])
        out[str(pid)] = Mesh(v, f, s, (*c, float(eps[n])) if len(c[1]) else (v, f, 0.0))  # no certificate: itself
    return out


def mesh_key(assets: Path = ASSETS) -> str:
    """The meshes the space decides on, as a signature hashes them (space/limits.py
    slacked): collision.npz's key (twin/tessellation.py content_key)."""
    st = (assets / "collision.npz").stat()
    return load_key(assets / "collision.npz", st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=4)
def load_key(path: Path, mtime: int, size: int) -> str:
    with np.load(path) as z:
        if "key" not in z.files:
            raise ValueError(f"{path.name} has no key (built before keys were stored): uv run python -m twin.restamp")
        return str(z["key"])


def read_scene(assets: Path = ASSETS, meshes: str | None = None) -> Scene:
    """The scene read anew (meshes: MESHES by default)."""
    read = lambda f: json.loads((assets / f).read_text())
    meshes = meshes or MESHES
    if meshes not in ("collision", "render"):
        raise ValueError(f"meshes: collision or render, not {meshes!r}")
    catalog = read("catalog.json")
    if meshes == "render":
        return Scene(load_glb(assets / "model.glb"), catalog, rig_of(assets), render=True)
    parts = mapped_collision(
        assets / "collision.npz"
    )  # the colliding parts only: the enclosed ones (collide: false) are no part's question
    missing = {e["id"] for e in catalog["parts"] if e.get("collide", True) is not False} - set(parts)
    if missing:  # the page's meshes are coarser than SLACK_MAX: never decide a colliding part on them
        raise ValueError(f"collision.npz lacks {len(missing)} colliding parts ({sorted(missing)[:3]}…): npm run build")
    return Scene(parts, catalog, rig_of(assets))


def load_scene(assets: Path = ASSETS, meshes: str | None = None) -> Scene:
    """read_scene, kept per (assets, meshes) until clear()."""
    return _load(assets, meshes or MESHES)


_load = lru_cache(maxsize=4)(read_scene)  # collision and render, per assets


def clear() -> None:
    """Forget the loaded scenes (a reader of rebuilt assets: space/runtime.py)."""
    _load.cache_clear()
