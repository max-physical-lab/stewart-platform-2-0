"""The plant's compiled models, kept as MuJoCo binaries (.mjb) and loaded without a compile (#398 follow-up, 12-06).

Compiling stewart XML in a process costs that process ~475 MB for good (footprint, oscar): the model is 49 MB, the rest is the
decoded meshes' memory, which malloc keeps after the spec is freed. Loading the same model from its .mjb costs ~100 MB (model and
data). So a model is compiled once, in a process of its own (`python -m plant.model`), and every plant loads the binary.

A model is named by everything it is made of: its inputs (plant/model.py `inputs`), the assets it reads (stewart XML and the meshes
in its meshdir, by content), the source of the code that builds it (source/jitcache.py key: plant/model.py's import closure, as this
process runs it) and MuJoCo's version. A binary is the same model bit for bit (mj_saveModel/mj_loadModel keep every field), so a plant
steps the same from either (tests/test_mjb.py). Where the code's key cannot be known (a source changed under this running process),
the model is compiled into a directory of this process alone and not shared.

A set (<name>.mjb, .vis.mjb, .json) is written by the compiling process through temporary files and renames, the json last: a set
without its json, or one that does not load, is compiled again. SP2_MJB_CACHE moves the cache (default ~/.cache/sp2-mjb). A set is
~290 MB (the physics model 49 MB, the visual meshes' 240 MB) and every change to the building code's closure names new ones, so each
compile drops the sets not loaded for GC_DAYS, then the least recently loaded ones past CAP_BYTES (`python -m plant.mjb gc [days]` by hand)."""

from __future__ import annotations

import atexit
import fcntl
import hashlib
import json
import logging
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import mujoco

from plant.mjlib import load_binary
from source.closure import ROOT
from source.jitcache import key as source_key

GC_DAYS = 2.0  # a set not loaded for this long is dropped at the next compile: a set is named by a code state, like a lane's venv (tools/felix-venv.sh gc,
# 2 days). Measured on felix, 12-06 to 12-11: ~26 new sets (7.4 GB) a day; the first value, 30 days, never dropped one and the cache reached 37 GB (#516)
CAP_BYTES = 10 * 10**9  # age alone does not bound a busy day: 111 sets (37 GB) on felix left it 14 GB free (#703). ~34 sets; on oscar, 12-13, 22 sets were
# loaded within the last hour and 36 within the last three, so the code states being worked on stay
COMPILE_S = 900  # s: the longest a compile may take (~70 s measured on oscar, 12-06)
_ASSETS: dict[tuple, str] = {}  # (xml, the files' stats) -> their content's digest: once a process and file version
_PRIVATE: list[str] = []
_SUFFIXES = (".json", ".mjb", ".vis.mjb")  # a set's files; dropped in this order, the json first: a reader never sees a marker without its binaries
_LOG = logging.getLogger("plant.mjb")


def cache_dir() -> Path:
    return Path(os.environ.get("SP2_MJB_CACHE") or Path.home() / ".cache" / "sp2-mjb")


@dataclass(frozen=True)
class Compiled:
    m: mujoco.MjModel  # the physics model
    visual: Path | None  # the visual meshes' model, loaded on the sightline's first ray (plant/visual.py Visual)
    lowest: float | None  # the world body's lowest point in the full model (the table's height); None without visual meshes


def _meshdir(xml: Path) -> Path:
    c = ET.parse(xml).getroot().find("compiler")
    return xml.parent / (c.get("meshdir", "") if c is not None else "")


def assets(xml: Path) -> str:
    """The digest of stewart XML and every file under its compiler meshdir (what its compile reads)."""
    meshdir = _meshdir(xml)
    files = [xml, *sorted(f for f in meshdir.rglob("*") if f.is_file())] if meshdir != xml.parent else [xml]
    stats = tuple((str(f.relative_to(xml.parent)), f.stat().st_mtime_ns, f.stat().st_size) for f in files)
    k = (str(xml), stats)
    if k not in _ASSETS:
        h = hashlib.sha256()
        for f, (rel, _, _) in zip(files, stats, strict=True):
            h.update(rel.encode() + b"\0" + f.read_bytes())
        _ASSETS[k] = h.hexdigest()
    return _ASSETS[k]


def name(inputs: dict) -> str | None:
    """The model's name (None: the building code's source cannot be known in this process)."""
    code = source_key(str(ROOT / "plant" / "model.py"))
    if code is None:
        return None
    h = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode())
    for part in (assets(Path(inputs["xml"])), code, mujoco.__version__):
        h.update(part.encode())
    return h.hexdigest()[:32]


def compiled(inputs: dict) -> Compiled:
    """The model for `inputs`, from the cache (compiled there first if it is not, or if its set does not load)."""
    n = name(inputs)
    out = _private(inputs) if n is None else cache_dir() / n
    try:
        return _load(out)
    except FileNotFoundError:  # (no json: not there, or half written; compiled below)
        pass
    except (OSError, ValueError, KeyError) as e:  # there and not loading (a json without its binary: MuJoCo's ValueError): compiled again, once, saying why
        _LOG.warning("plant/mjb.py: %s does not load (%s): compiling it again", out.name, e)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(str(out) + ".lock", "w") as lock:  # one compile per model at a time, across processes
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _load(out)  # (another process built it while this one waited)
        except (OSError, ValueError, KeyError):
            _drop(out)
        _build(inputs, out, n)
    if n is not None:
        gc(GC_DAYS)
    return _load(out)  # (a fresh set that does not load raises here: no compile loop)


def _load(out: Path) -> Compiled:
    meta = json.loads(Path(str(out) + ".json").read_text())
    with open(str(out) + ".mjb", "rb") as f:
        m = load_binary(f.fileno())  # (a mapping, not a read buffer: plant/mjlib.py)
    vis = Path(str(out) + ".vis.mjb")
    if meta["visual"] and not vis.is_file():
        raise OSError(f"{vis}: missing")
    try:
        os.utime(str(out) + ".json")  # loaded now (`gc`'s clock)
    except OSError:
        pass  # (a cache this process may not touch: it still loads)
    return Compiled(m, vis if meta["visual"] else None, meta["lowest"])


def _private(inputs: dict) -> Path:
    """Where a model whose code is unknown is compiled: a directory of this process alone, removed at its exit."""
    if not _PRIVATE:
        _PRIVATE.append(tempfile.mkdtemp(prefix=f"sp2-mjb-{os.getpid()}-"))
        atexit.register(shutil.rmtree, _PRIVATE[0], True)
    return Path(_PRIVATE[0]) / hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:32]


def _drop(base: Path) -> None:
    for suffix in _SUFFIXES:
        Path(str(base) + suffix).unlink(missing_ok=True)


def _build(inputs: dict, out: Path, n: str | None) -> None:
    cmd = [sys.executable, "-m", "plant.model", str(out), *([n] if n is not None else [])]
    r = subprocess.run(cmd, input=json.dumps(inputs), text=True, capture_output=True, cwd=ROOT, timeout=COMPILE_S)
    if r.returncode != 0:
        raise RuntimeError(f"plant/model.py could not compile the model (exit {r.returncode}): {r.stderr.strip()[-4000:]}")


def gc(days: float = GC_DAYS, cap: int = CAP_BYTES) -> int:
    """Drop the models not loaded for `days`, then the least recently loaded ones until the sets hold at most `cap` bytes (the last loaded stays
    whatever its size), and what a killed compile left (a binary without its json, a temporary) a day old; -> how many sets. A plant keeps its
    visual binary open (plant/visual.py Visual), so a set dropped under it stays readable to it; the lock files stay (empty; removing one another
    process holds would split the lock)."""
    gone, held, now = 0, 0, time.time()
    d = cache_dir()
    sets = sorted(((used, meta.with_suffix("")) for meta in d.glob("*.json") if (used := _mtime(meta)) is not None), reverse=True)
    for i, (used, base) in enumerate(sets):
        held += sum(_bytes(Path(str(base) + suffix)) for suffix in _SUFFIXES)
        if used < now - days * 86400 or (i > 0 and held > cap):
            _drop(base)
            gone += 1
    for f in [*d.glob("*.tmp"), *d.glob("*.mjb")]:
        if (used := _mtime(f)) is not None and used < now - 86400 and (f.suffix == ".tmp" or not (f.parent / (f.name.split(".")[0] + ".json")).exists()):
            f.unlink(missing_ok=True)
    return gone


def _mtime(f: Path) -> float | None:
    try:
        return f.stat().st_mtime
    except FileNotFoundError:  # (another process dropped it meanwhile)
        return None


def _bytes(f: Path) -> int:
    try:
        return f.stat().st_size
    except FileNotFoundError:  # (a model without visual meshes; or dropped meanwhile)
        return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["gc"]:
        print(f"plant/mjb.py: {gc(float(sys.argv[2]) if len(sys.argv) > 2 else GC_DAYS)} models dropped")
