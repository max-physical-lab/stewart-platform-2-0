"""docs/mechanics.md §3's table is the model's numbers (mech/doctable.py), not typed ones: the doc differs from the model → this fails (#918)."""

import pytest

from mech import doctable
from tests.built import model_path


def test_the_doc_table_is_the_models():
    model_path()
    assert doctable.check() == [], (
        "docs/mechanics.md §3 drifted from the model: `uv run python -m mech.doctable --write`"
    )


def test_a_number_off_by_more_than_the_tolerance_is_a_difference():
    fresh = "| 質量 | 頂板 0.438 kg；每腿 0.197 kg |"
    assert doctable.differences(fresh, fresh) == []
    assert doctable.differences("| 質量 | 頂板 0.440 kg；每腿 0.197 kg |", fresh) == []  # 0.5 %: a tessellation's worth
    off = doctable.differences("| 質量 | 頂板 0.438 kg；每腿 0.110 kg |", fresh)  # the stale value #918 found
    assert len(off) == 1 and "0.110" in off[0]


def test_changed_wording_or_a_dropped_row_is_a_difference():
    fresh = "| 質量 | 頂板 0.438 kg |\n| 重力 | 0.291 N·m |"
    assert doctable.differences("| 質量 | 頂板 0.438 kg |", fresh)
    assert doctable.differences(fresh.replace("重力", "重量"), fresh)


def test_the_doc_carries_the_block():
    assert doctable.BEGIN in doctable.DOC.read_text() and doctable.END in doctable.DOC.read_text()
    with pytest.raises(ValueError):
        doctable.block("no markers here")
