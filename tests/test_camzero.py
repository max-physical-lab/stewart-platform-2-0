"""calrun.zero.apply{source: camera} (host/camzero.py): every refusal that comes before the store or the re-zero is pure; the one write goes
through calwrites.zero_apply(source="camera") and is checked by monkeypatching it. The module imports no camera or mujoco code."""

from __future__ import annotations

import ast
import math
import pathlib
from types import SimpleNamespace

import numpy as np
import pytest

from host import calwrites, camzero
from host.refused import Refused

REST = [0.0, 0.0, 0.02, 0.0, 0.0, 0.0]


def _read(leg: int, **over) -> dict:
    base = {"leg": leg, "truth": 0.02, "q": 0.02, "sd": math.radians(0.2), "folded": False, "ambiguous": False, "slipped": False}
    return {**base, **over}


def _eng(q=REST):
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off", q=np.asarray(q, float)))
    return SimpleNamespace(m=machine, s=SimpleNamespace(calib=SimpleNamespace(zero_error=np.zeros(6))))


def _msg(reads, legs="2", **over) -> dict:
    return {"source": "camera", "legs": legs, "expect_rev": 1, "reading": reads, **over}


@pytest.fixture
def board_ok(monkeypatch):
    monkeypatch.setattr(camzero, "_board_model_ok", lambda: True)


@pytest.fixture
def writes(monkeypatch):
    calls = []
    monkeypatch.setattr(calwrites, "zero_apply", lambda *a, **k: calls.append((a, k)) or "zeroed")
    return calls


def test_a_settled_reading_is_written_once_as_the_camera_source(board_ok, writes):
    out = camzero.apply(_eng(), _msg({2: _read(2)}))
    assert out == "zeroed"
    (args, kw), = writes
    assert args[1] == [2] and kw["source"] == "camera" and args[3] == 1
    assert len(args[2]) == 6 and all(math.isfinite(x) for x in args[2])


@pytest.mark.parametrize(("flag", "word"), [("slipped", "slipped"), ("folded", "folded"), ("ambiguous", "both branches")])
def test_a_branch_the_camera_cannot_settle_is_refused(board_ok, writes, flag, word):
    with pytest.raises(Refused, match=word):
        camzero.apply(_eng(), _msg({2: _read(2, **{flag: True})}))
    assert writes == []


def test_a_one_sigma_over_a_third_of_a_degree_is_refused(board_ok, writes):
    with pytest.raises(Refused, match="sd"):
        camzero.apply(_eng(), _msg({2: _read(2, sd=math.radians(0.5))}))
    assert writes == []


def test_a_nan_sd_or_truth_is_refused(board_ok, writes):
    with pytest.raises(Refused, match="sd"):
        camzero.apply(_eng(), _msg({2: _read(2, sd=math.nan)}))
    with pytest.raises(Refused, match="finite"):
        camzero.apply(_eng(), _msg({2: _read(2, truth=math.nan)}))
    assert writes == []


def test_every_requested_leg_needs_its_reading(board_ok, writes):
    with pytest.raises(Refused, match="no camera reading for leg 3"):
        camzero.apply(_eng(), _msg({2: _read(2)}, legs="2,3"))
    assert writes == []


def test_a_leg_that_moved_since_the_still_is_refused(board_ok, writes):
    moved = [0.0, 0.0, 0.02 + 0.01, 0.0, 0.0, 0.0]  # 0.01 rad: far past STILL
    with pytest.raises(Refused, match="moved"):
        camzero.apply(_eng(moved), _msg({2: _read(2)}))
    assert writes == []


def test_a_twin_or_missing_board_model_is_refused(monkeypatch, writes):
    monkeypatch.setattr(camzero, "CalStore", lambda p: SimpleNamespace(read=lambda: {"board": {"model": {"twin_suspect": True}}}))
    with pytest.raises(Refused, match="board model"):
        camzero.apply(_eng(), _msg({2: _read(2)}))
    assert writes == []


def test_the_module_imports_no_camera_or_simulator_code():
    tree = ast.parse(pathlib.Path(camzero.__file__).read_text())
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    banned = ("cv2", "mujoco", "balance.camera", "ident", "vision")
    assert [m for m in names if m.split(".")[0] in banned] == []
