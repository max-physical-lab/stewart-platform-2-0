"""The citation guard on Markdown docs (tests/cite_guard.py `_md_spans`, `stale_symbols`): planted cases for each form, and the check
of the repo's own docs against its own classes (their file paths: tests/test_repo_rules.py)."""

from __future__ import annotations

from pathlib import Path

from tests.cite_guard import DOC_SUFFIXES, Classes, Index, stale_in, stale_symbols
from tests.helpers import tracked

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("*.py", "*.md")  # any class a doc names can lose a member (source/affected.py)


def _index() -> Index:
    return Index(tracked=["docs/a.md", "host/sense/marker.py", "web/control/x.js"], hwc=["hwc/web/agent.js"])


def test_a_backticked_doc_path_that_is_gone_is_flagged() -> None:
    assert stale_in([("docs/a.md", "see `host/cal/marker.py` and `host/sense/marker.py`\n")], _index()) == [
        "docs/a.md:1 -> host/cal/marker.py"
    ]


def test_a_doc_path_resolves_from_the_root_the_citing_dir_or_the_hwc_package() -> None:
    text = "`host/sense/marker.py`, `../host/sense/marker.py`, `hwc/web/agent.js`\n"
    assert stale_in([("docs/a.md", text)], _index()) == []


def test_only_one_word_backticked_paths_are_cites() -> None:
    text = "bare `rig.json`; template `<state>/x/y.json`; glob `tests/*.js`; quote `3/4 files · waiting for model.glb`; prose host/gone.py\n"
    assert stale_in([("docs/a.md", text)], _index()) == []


def test_docs_name_members_the_classes_have() -> None:
    """A doc's `Class.member` is one the reader can find: 27 were not, among them the E-stop path's (#842). Repoint it."""
    read = {s: [(f, (ROOT / f).read_text(encoding="utf-8")) for f in tracked(*s)] for s in ((".py",), DOC_SUFFIXES)}
    bad = stale_symbols(read[DOC_SUFFIXES], Classes(read[(".py",)]))
    assert not bad, f"docs name members their classes do not have (repoint, or drop the name): {bad}"


def test_a_member_its_class_lost_is_flagged() -> None:
    code = "class Base:\n    def run(self):\n        self.halt = 1\nclass Sub(Base):\n    rate: int = 0\nclass Far(outside.Thing):\n    pass\n"
    classes = Classes([("m.py", code)])
    gone = "`Base._run`, `Sub._run(x)`\n"
    assert stale_symbols([("d.md", gone)], classes) == ["d.md:1 -> Base._run", "d.md:1 -> Sub._run"]
    kept = (
        "`Sub.run`, `Sub.halt`, `Sub.rate`; an outside base `Far.join`; an outside class `Queue.put`; prose Base._run\n"
    )
    assert stale_symbols([("d.md", kept)], classes) == []
