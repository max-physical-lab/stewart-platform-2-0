"""The file-citation guard on Markdown docs (tests/cite_guard.py `_md_spans`): planted cases, so a doc cite that goes stale fails here."""

from __future__ import annotations

from tests.cite_guard import Index, stale_in


def _index() -> Index:
    return Index(tracked=["docs/a.md", "host/sense/marker.py", "web/control/x.js"], hwc=["hwc/web/agent.js"])


def test_a_backticked_doc_path_that_is_gone_is_flagged() -> None:
    assert stale_in([("docs/a.md", "see `host/cal/marker.py` and `host/sense/marker.py`\n")], _index()) == ["docs/a.md:1 -> host/cal/marker.py"]


def test_a_doc_path_resolves_from_the_root_the_citing_dir_or_the_hwc_package() -> None:
    text = "`host/sense/marker.py`, `../host/sense/marker.py`, `hwc/web/agent.js`\n"
    assert stale_in([("docs/a.md", text)], _index()) == []


def test_only_one_word_backticked_paths_are_cites() -> None:
    text = "bare `rig.json`; template `<state>/x/y.json`; glob `tests/*.js`; quote `3/4 files · waiting for model.glb`; prose host/gone.py\n"
    assert stale_in([("docs/a.md", text)], _index()) == []
