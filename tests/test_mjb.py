"""plant/mjb.py: the plant's models compiled once, in a process of their own, and loaded from MuJoCo binaries. A loaded model is the
compiled one bit for bit (it steps the same); a model is compiled once per name (a second load spawns nothing); the name moves with
every input, the assets' content and the building code. Broken variants: a cache keyed without the inputs loads the wrong ball; one
that does not wait for the json marker loads a half-written binary (the marker test)."""

from __future__ import annotations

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


def test_a_model_is_compiled_once(cache, monkeypatch):
    i = _inputs()
    mjb.compiled(i)

    def no_child(*a, **kw):
        raise AssertionError("a second load compiled again")

    monkeypatch.setattr(mjb.subprocess, "run", no_child)
    assert mjb.compiled(i).m.nq > 0


def test_the_name_moves_with_inputs_assets_and_code(cache, monkeypatch):
    a, b = _inputs("golf"), _inputs("pingpong")
    assert mjb.name(a) != mjb.name(b) and mjb.name(a) != mjb.name(_inputs(dt=1e-3))
    base = mjb.name(a)
    monkeypatch.setattr(mjb, "_assets", lambda xml: "other assets")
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
    monkeypatch.setattr(mjb, "_assets", lambda xml: "x")
    with pytest.raises(RuntimeError, match="could not compile"):
        mjb.compiled(i)
