"""The geometric identification study (ident/geomstudy): the doc's tables are what the frozen study files give (docs/
geometric-identification.md's marked blocks against bench/results/2026-12-01-geomid/study), the marked blocks are rewritten and
nothing else, and an early capture becomes a row as its frames say."""

import numpy as np
import pytest

from ident.geomstudy import DATA, DOC
from ident.geomstudy import data as D
from ident.geomstudy.summary import parts, synced
from space.scene import home_pose


def test_the_docs_tables_are_the_study_files():
    """Regenerate with `uv run python -m ident.geomstudy doc` when a study file changes (docs/geometric-identification.md)."""
    text = DOC.read_text()
    assert synced(text, parts(DATA)) == text


def test_only_the_marked_blocks_are_rewritten_and_every_key_is_marked_once():
    text = "intro `geomstudy:x` in prose\n<!-- geomstudy:a -->\nold\n<!-- /geomstudy:a -->\nmid\n<!-- geomstudy:b -->\n<!-- /geomstudy:b -->\nend"
    out = synced(text, {"a": "A1\nA2", "b": "B"})
    assert out == "intro `geomstudy:x` in prose\n<!-- geomstudy:a -->\nA1\nA2\n<!-- /geomstudy:a -->\nmid\n<!-- geomstudy:b -->\nB\n<!-- /geomstudy:b -->\nend"
    assert synced(out, {"a": "A1\nA2", "b": "B"}) == out  # (idempotent)
    with pytest.raises(KeyError, match="does not mark"):
        synced(text, {"a": "", "b": "", "c": ""})
    with pytest.raises(KeyError, match="does not give"):
        synced(text, {"a": ""})


def test_a_capture_keeps_the_corners_most_frames_saw_at_their_median():
    frame = {"ids": list(range(20)), "px": [[float(i), 2.0 * i] for i in range(20)]}
    dets = [frame] * 4 + [{"ids": list(range(21)), "px": [[float(i) + 1, 2.0 * i] for i in range(21)]}]
    r = {"k": 3, "dets": dets, "q1": [0.0] * 6, "q2": [0.2] * 6, "pose": home_pose().tolist()}
    row = D.capture_row(r, "test", "rep")
    assert row is not None and row["ids"] == list(range(20))  # (corner 20: one frame of five, under COVER)
    assert np.allclose(row["px"][5], [5.0, 10.0]) and np.allclose(row["q"], 0.1)
    assert D.capture_row({**r, "dets": dets[:4]}, "test", "rep") is None  # (fewer than MIN_DETS frames)
