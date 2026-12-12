"""plant/mjb.py: the plant's models compiled once, in a process of their own, and loaded from MuJoCo binaries. A loaded model is the
compiled one bit for bit (it steps the same); a model is compiled once per name (a second load spawns nothing); the name moves with
every input, the assets' content and the building code. Broken variants: a cache keyed without the inputs loads the wrong ball; one
that does not wait for the json marker loads a half-written binary (the marker test)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import mujoco
import numpy as np
import pytest

from core.paths import ASSETS
from hw.ball import BALLS
from hw.params import drive as drive_of
from hw.servo import load
from core.rig import rig_of
from plant import mjb
from plant import model as pm
from plant.mjlib import load_binary
from plant.visual import Visual


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_MJB_CACHE", str(tmp_path / "mjb"))
    return tmp_path / "mjb"


def _inputs(ball="golf", dt=None) -> dict:
    p, fixed = load()
    return pm.inputs(ASSETS / "stewart.xml", p["dt"] if dt is None else dt, drive_of(rig_of(), fixed["j0"]), BALLS[ball], None)


def _steps(m: mujoco.MjModel, n: int = 200) -> np.ndarray:
    d = mujoco.MjData(m)
    d.ctrl[:] = 0.01
    for _ in range(n):
        mujoco.mj_step(m, d)
    return np.concatenate([d.qpos, d.qvel])


def test_a_loaded_model_is_the_compiled_one_bit_for_bit(cache):
    i = _inputs()
    c = mjb.compiled(i)
    direct = pm.specs(i)[0].compile()
    assert c.m.nbuffer == direct.nbuffer
    assert np.array_equal(_steps(c.m), _steps(direct))
    assert c.visual is not None and c.visual.exists() and c.lowest is not None


def _fields(m: mujoco.MjModel) -> dict:
    """Every numeric field of a model (what a load must reproduce)."""
    out = {}
    for k in dir(m):
        if k.startswith("_"):
            continue
        v = getattr(m, k)
        if isinstance(v, np.ndarray | int | float):
            out[k] = v
    return out


def _frames(m: mujoco.MjModel, n: int = 200) -> np.ndarray:
    """n steps from a fixed kick and control (the ball and the plate in contact, the drives moving): [qpos, qvel] per step."""
    d = mujoco.MjData(m)
    rng = np.random.default_rng(7)
    d.qvel[:] = rng.normal(0.0, 0.2, m.nv)
    d.ctrl[:] = rng.uniform(-0.05, 0.05, m.nu)
    out = np.empty((n, m.nq + m.nv))
    for i in range(n):
        mujoco.mj_step(m, d)
        out[i] = np.concatenate([d.qpos, d.qvel])
    return out


def test_a_mapped_load_is_the_path_load_bit_for_bit(cache):
    """plant/mjlib.py load_binary (MuJoCo's loader from a mapping of the file) against from_binary_path (its own read buffer): every
    numeric field equal, and the same 200 steps of qpos and qvel, bit for bit (the physics does not move with the loader)."""
    i = _inputs()
    mjb.compiled(i)
    path = cache / f"{mjb.name(i)}.mjb"
    with open(path, "rb") as f:
        mapped = load_binary(f.fileno())
    path_loaded = mujoco.MjModel.from_binary_path(str(path))
    assert mapped.nbuffer == path_loaded.nbuffer
    fa, fb = _fields(mapped), _fields(path_loaded)
    assert fa.keys() == fb.keys()
    differ = [k for k in fa if not _same(fa[k], fb[k])]
    assert differ == []
    assert np.array_equal(_frames(mapped), _frames(path_loaded))


def _same(a, b) -> bool:
    if isinstance(a, np.ndarray):
        return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()
    return a == b


def test_the_visual_model_maps_the_same_as_its_path(cache):
    c = mjb.compiled(_inputs())
    assert c.visual is not None
    with open(c.visual, "rb") as f:
        mapped = load_binary(f.fileno())
    path_loaded = mujoco.MjModel.from_binary_path(str(c.visual))
    fa, fb = _fields(mapped), _fields(path_loaded)
    assert [k for k in fa if not _same(fa[k], fb[k])] == []


def test_a_model_is_compiled_once(cache, monkeypatch):
    i = _inputs()
    mjb.compiled(i)

    def no_child(*a, **kw):
        raise AssertionError("a second load compiled again")

    monkeypatch.setattr(mjb.subprocess, "run", no_child)
    assert mjb.compiled(i).m.nq > 0


def test_the_name_moves_with_inputs_assets_and_code(cache, monkeypatch):
    a = _inputs("golf")
    same = mjb.assets(Path(a["xml"]))
    monkeypatch.setattr(mjb, "assets", lambda xml: same)  # the inputs alone vary (another XML path: its assets the same)
    base = mjb.name(a)
    variants = [
        _inputs("pingpong"),
        _inputs(dt=1e-3),
        {**a, "drive": {**a["drive"], "inertia": a["drive"]["inertia"] * 1.01}},
        {**a, "rig": {"legs": [[0.0] * 11] * 6}},
        {**a, "xml": str(ASSETS / "other.xml")},
    ]
    assert len({base, *(mjb.name(v) for v in variants)}) == len(variants) + 1  # every input names a model of its own
    monkeypatch.setattr(mjb, "assets", lambda xml: "other assets")
    assert mjb.name(a) != base
    monkeypatch.undo()
    monkeypatch.setattr(mjb, "source_key", lambda owner: "other code")
    assert mjb.name(a) != base
    monkeypatch.setattr(mjb, "source_key", lambda owner: None)
    assert mjb.name(a) is None  # (unknown code: compiled into a directory of this process, never shared)


def test_a_binary_without_its_marker_is_built_again(cache, monkeypatch):
    i = _inputs()
    n = mjb.name(i)
    assert n is not None
    cache.mkdir(parents=True)
    Path(cache / f"{n}.mjb").write_bytes(b"half written")  # a compile that died before its json
    assert mjb.compiled(i).m.nq > 0


def test_a_failed_compile_says_why(cache, monkeypatch):
    i = {**_inputs(), "xml": str(ASSETS / "missing.xml")}
    monkeypatch.setattr(mjb, "assets", lambda xml: "x")
    with pytest.raises(RuntimeError, match="could not compile"):
        mjb.compiled(i)


def test_a_set_that_does_not_load_is_built_again(cache, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # (MuJoCo logs the torn binary to MUJOCO_LOG.TXT in the working directory)
    i = _inputs()
    c = mjb.compiled(i)
    assert c.visual is not None
    n = mjb.name(i)
    (cache / f"{n}.mjb").write_bytes(b"torn")  # a binary the disk lost (its json was there)
    c.visual.unlink()  # and the visual model gone
    c2 = mjb.compiled(i)
    assert c2.m.nq == c.m.nq and c2.visual is not None and c2.visual.is_file()


def test_the_compile_refuses_a_name_its_code_does_not_give(cache, tmp_path):
    assert mjb.name(_inputs()) is not None  # (the check compares two names: the code's own is known here)
    with pytest.raises(SystemExit, match="code changed"):
        pm.build(_inputs(), str(tmp_path / "x"), "a name of other code")
    assert not list(tmp_path.glob("x*"))


def test_gc_drops_old_sets_and_what_a_killed_compile_left_and_keeps_the_rest(cache):
    i = _inputs()
    mjb.compiled(i)
    n = mjb.name(i)
    old = time.time() - 40 * 86400
    for stale in ("aaaa.json", "aaaa.mjb", "bbbb.mjb", "cccc.mjb.123.tmp"):  # an old set, a binary without its json, a temporary
        (cache / stale).write_bytes(b"x")
        os.utime(cache / stale, (old, old))
    assert mjb.gc() == 1
    assert sorted(p.name for p in cache.iterdir() if not p.name.endswith(".lock")) == sorted([f"{n}.json", f"{n}.mjb", f"{n}.vis.mjb"])


def test_gc_holds_the_cache_under_its_cap_dropping_the_least_recently_loaded(cache):
    """The cache is bounded by size, not age alone (#703): a day of commits and worktrees names a new set each. The clock is the json's time (a load
    moves it, `_load`); the binaries here are dated the other way round."""
    cache.mkdir(parents=True)
    now = time.time()
    for age, n in enumerate(("newest", "second", "third", "oldest")):
        for suffix, mtime in ((".mjb", now - 10 + age), (".vis.mjb", now - 10 + age), (".json", now - age)):
            (cache / f"{n}{suffix}").write_bytes(b"x" * 100)  # 300 B a set
            os.utime(cache / f"{n}{suffix}", (mtime, mtime))

    def held() -> list[str]:
        return sorted({p.name.split(".")[0] for p in cache.iterdir()})

    assert mjb.gc(cap=1200) == 0 and len(held()) == 4
    assert mjb.gc(cap=650) == 2 and held() == ["newest", "second"]
    assert mjb.gc(cap=1) == 1 and held() == ["newest"]  # the last loaded stays, whatever its size


def test_a_plant_reads_its_visual_model_after_the_cache_dropped_it(cache):
    c = mjb.compiled(_inputs())
    assert c.visual is not None
    vis = Visual(c.visual)
    c.visual.unlink()  # gc dropped the set while the plant had not cast its first ray
    m, _ = vis.at(mujoco.MjData(c.m))
    assert m.ngeom > 0


def test_a_cached_model_is_loaded_from_a_mapping_not_from_path(cache, monkeypatch):
    """mjb._load maps the binary (load_binary): from_binary_path reads the whole file into a buffer first, whose pages stayed in the
    footprint (#485). Broken variant: _load through from_binary_path fails here (the monkeypatch)."""
    i = _inputs()
    mjb.compiled(i)  # the set on disk

    def no_buffer(*a, **kw):
        raise AssertionError("a cached model was read through from_binary_path (a buffer of the whole file)")

    monkeypatch.setattr(mujoco.MjModel, "from_binary_path", staticmethod(no_buffer))
    c = mjb.compiled(i)
    assert c.m.nbuffer > 0
