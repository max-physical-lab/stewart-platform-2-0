"""The plant's compiled models, kept as MuJoCo binaries (.mjb) and loaded without a compile (#398 follow-up, 12-06).

Compiling stewart XML in a process costs that process ~475 MB for good (footprint, oscar): the model is 49 MB, the rest is the
decoded meshes' memory, which malloc keeps after the spec is freed. Loading the same model from its .mjb costs ~100 MB (model and
data). So a model is compiled once, in a process of its own (`python -m plant.model`), and every plant loads the binary.

A model is named by everything it is made of: its inputs (plant/model.py `inputs`), the assets it reads (stewart XML and the meshes
in its meshdir, by content), the source of the code that builds it (source/jitcache.py key: plant/model.py's import closure, as this
process runs it) and MuJoCo's version. A binary is the same model bit for bit (mj_saveModel/mj_loadModel keep every field), so a plant
steps the same from either (tests/test_mjb.py). Where the code's key cannot be known (a source changed under this running process),
the model is compiled into a directory of this process alone and not shared.

SP2_MJB_CACHE moves the cache (default ~/.cache/sp2-mjb). Entries are small (~50 MB each) and few (one per ball, drive fit and
identified rig); `python -m plant.mjb gc [days]` drops the ones not loaded for that long (default 30)."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import mujoco

from source.closure import ROOT
from source.jitcache import key as source_key

_ASSETS: dict[tuple, str] = {}  # (xml, the files' stats) -> their content's digest: once a process and file version
_PRIVATE: list[str] = []


def cache_dir() -> Path:
    return Path(os.environ.get("SP2_MJB_CACHE") or Path.home() / ".cache" / "sp2-mjb")


@dataclass(frozen=True)
class Compiled:
    m: mujoco.MjModel  # the physics model
    visual: Path | None  # the visual meshes' model, loaded on the sightline's first ray (plant/visual.py Visual)
    lowest: float | None  # the world body's lowest point in the full model (the table's height); None without visual meshes


def _assets(xml: Path) -> str:
    """The digest of stewart XML and every file in its meshdir (what its compile reads)."""
    meshdir = xml.parent / "meshes"
    files = [xml, *sorted(meshdir.iterdir())] if meshdir.is_dir() else [xml]
    stats = tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files)
    k = (str(xml), stats)
    if k not in _ASSETS:
        h = hashlib.sha256()
        for f in files:
            h.update(f.name.encode() + b"\0" + f.read_bytes())
        _ASSETS[k] = h.hexdigest()
    return _ASSETS[k]


def name(inputs: dict) -> str | None:
    """The model's name (None: the building code's source cannot be known in this process)."""
    code = source_key(str(ROOT / "plant" / "model.py"))
    if code is None:
        return None
    h = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode())
    for part in (_assets(Path(inputs["xml"])), code, mujoco.__version__):
        h.update(part.encode())
    return h.hexdigest()[:32]


def compiled(inputs: dict) -> Compiled:
    """The model for `inputs`, from the cache (compiled there first if it is not)."""
    n = name(inputs)
    if n is None:
        if not _PRIVATE:
            _PRIVATE.append(tempfile.mkdtemp(prefix=f"sp2-mjb-{os.getpid()}-"))
        out = Path(_PRIVATE[0]) / hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:32]
    else:
        out = cache_dir() / n
    meta = out.with_suffix(".json")
    if not meta.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(str(out) + ".lock", "w") as lock:  # one compile per model at a time, across processes
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not meta.exists():  # (another process may have built it while this one waited)
                _build(inputs, out)
    os.utime(meta)  # loaded now (`gc`'s clock)
    lowest = json.loads(meta.read_text())["lowest"]
    vis = Path(str(out) + ".vis.mjb")
    return Compiled(mujoco.MjModel.from_binary_path(str(out) + ".mjb"), vis if vis.exists() else None, lowest)


def _build(inputs: dict, out: Path) -> None:
    r = subprocess.run([sys.executable, "-m", "plant.model", str(out)], input=json.dumps(inputs), text=True, capture_output=True, cwd=ROOT)
    if r.returncode != 0:
        raise RuntimeError(f"plant/model.py could not compile the model (exit {r.returncode}): {r.stderr.strip()[-2000:]}")


def gc(days: float = 30.0) -> int:
    """Drop the models not loaded for `days`; -> how many."""
    gone, cutoff = 0, time.time() - days * 86400
    for meta in cache_dir().glob("*.json"):
        if meta.stat().st_mtime < cutoff:
            base = str(meta.with_suffix(""))
            for suffix in (".json", ".mjb", ".vis.mjb", ".lock"):
                Path(base + suffix).unlink(missing_ok=True)
            gone += 1
    return gone


if __name__ == "__main__":
    if sys.argv[1:2] == ["gc"]:
        print(f"plant/mjb.py: {gc(float(sys.argv[2]) if len(sys.argv) > 2 else 30.0)} models dropped")
