"""tests/scanfacts.py: a warm scan and a cold one are the same facts (so an incremental lint judges what the full one does), an edited
file is the only one extracted again, and a change to the extractor's code throws the cache away (lint speed, #1022)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests import scanfacts
from tests.classfacts import class_bodies, class_heads
from tests.helpers import tracked
from tests.scanfacts import scan

SELECTED_BY = ("core/*.py", "kin/*.py", "source/*.py")

OWNER = """
ALLOWED = {"a.py": 1}
def count(rel, tree):
    return len(tree.body)
"""
OWNER_CODE_CHANGED = OWNER.replace("len(tree.body)", "len(tree.body) + 1")
OWNER_DATA_CHANGED = OWNER.replace('{"a.py": 1}', '{"a.py": 2, "b.py": 3}')


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SP2_SCAN_CACHE", str(tmp_path / "cache"))
    return tmp_path


def repo(root: Path, **files: str) -> list[str]:
    for name, text in files.items():
        (root / name).write_text(text)
    return sorted(files)


def counting(calls: list[str]):
    def count(rel: str, tree: ast.Module) -> int:
        calls.append(rel)
        return len(tree.body)

    return count


def test_a_warm_scan_is_the_cold_scan_and_extracts_nothing(cache: Path) -> None:
    owner = cache / "owner.py"
    owner.write_text(OWNER)
    files = repo(cache, **{"a.py": "x = 1\ny = 2\n", "b.py": "z = 3\n"})
    calls: list[str] = []
    cold = scan(str(owner), files, counting(calls), root=cache)
    assert cold == {"a.py": 2, "b.py": 1} and sorted(calls) == files
    calls.clear()
    assert scan(str(owner), files, counting(calls), root=cache) == cold
    assert calls == []


def test_an_edited_file_is_the_only_one_extracted_and_the_result_is_a_cold_run_of_the_new_tree(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = cache / "owner.py"
    owner.write_text(OWNER)
    files = repo(cache, **{"a.py": "x = 1\n", "b.py": "z = 3\n"})
    scan(str(owner), files, counting([]), root=cache)
    repo(cache, **{"a.py": "x = 1\ny = 2\nw = 3\n"})
    calls: list[str] = []
    warm = scan(str(owner), files, counting(calls), root=cache)
    assert calls == ["a.py"] and warm == {"a.py": 3, "b.py": 1}
    monkeypatch.setenv("SP2_SCAN_CACHE", str(cache / "cold"))  # an empty cache: every file extracted
    assert scan(str(owner), files, counting([]), root=cache) == warm


def test_a_deleted_file_leaves_the_cache_and_a_changed_extractor_does_not_reuse_it(cache: Path) -> None:
    owner = cache / "owner.py"
    owner.write_text(OWNER)
    files = repo(cache, **{"a.py": "x = 1\n", "b.py": "z = 3\n"})
    scan(str(owner), files, counting([]), root=cache)
    (cache / "b.py").unlink()
    calls: list[str] = []
    assert scan(str(owner), ["a.py"], counting(calls), root=cache) == {"a.py": 1} and calls == []
    owner.write_text(OWNER_CODE_CHANGED)  # the extractor's module changed: nothing cached under the old code is read
    scan(str(owner), ["a.py"], counting(calls), root=cache)
    assert calls == ["a.py"]


def test_an_edit_to_a_named_allow_list_keeps_the_cache_and_an_edit_to_code_does_not(cache: Path) -> None:
    for i, text in enumerate((OWNER, OWNER_DATA_CHANGED, OWNER_CODE_CHANGED)):
        (cache / f"o{i}.py").write_text(text)
    k = [scanfacts.code_key(str(cache / f"o{i}.py"), ("ALLOWED",)) for i in range(3)]
    assert k[0] == k[1] and k[0] != k[2]
    assert scanfacts.code_key(str(cache / "o0.py"), ()) != scanfacts.code_key(
        str(cache / "o1.py"), ()
    )  # (unnamed: the whole file is the key)


def test_the_production_extractors_give_the_same_facts_cold_and_warm(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = [f for f in tracked(".py") if f.startswith(("core/", "kin/", "source/"))]
    for extractor, stem in ((class_heads, "heads"), (class_bodies, "bodies")):
        monkeypatch.setenv("SP2_SCAN_CACHE", "off")
        cold = extractor(files)
        monkeypatch.setenv("SP2_SCAN_CACHE", str(cache / stem))
        first, warm = extractor(files), extractor(files)
        assert cold == first == warm
        assert any((cache / stem).glob(f"classfacts.{stem}.*.json"))
