"""The shared product cache's key carries the code that searches (#828, judge split #832). space/space.py search_code() hashes space/pipeline.py's
import closure; space/__main__.py takes it into the kept.make key, so an entry is never reused across code. It is not in the judge
(space_signature, assets_signature): a code change keeps a stored search, and the behavioral pin (tests/test_space_search.py) catches a
changed output. Mutation check: an identical copy of that closure hashes the same; a change to one of its files changes the hash."""

SELECTED_BY = (
    "space/*.py",
    "source/*.py",
    "core/*.py",
    "kin/*.py",
    "twin/tessellation.py",
)  # space/pipeline.py's import closure, as search_code() takes it

from source import closure
from space import space as sp


def _copy_closure(root):
    for f in sorted(closure.imports(["space/pipeline.py"])):
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_bytes((closure.ROOT / f).read_bytes())


def test_an_identical_copy_of_the_search_code_hashes_the_same(tmp_path, monkeypatch):
    _copy_closure(tmp_path)
    real = sp.search_code.__wrapped__()  # the uncached hash (the cache would hide a change within one process)
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    assert sp.search_code.__wrapped__() == real


def test_a_change_to_the_search_code_changes_the_key(tmp_path, monkeypatch):
    _copy_closure(tmp_path)
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    before = sp.search_code.__wrapped__()
    target = tmp_path / "space" / "space.py"  # in the closure: an executable change, not a comment
    target.write_text(target.read_text() + "\n_MUTANT = 1\n")
    assert sp.search_code.__wrapped__() != before
