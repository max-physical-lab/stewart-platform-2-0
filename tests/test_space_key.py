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

import json
import runpy
import sys

from source import closure
from space import pipeline, scene, signature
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


def test_a_deploy_build_takes_a_kept_search_the_judge_accepts_and_a_developers_run_matches_code(tmp_path, monkeypatch):
    """#832: the judge keeps a stored search across a code change, so a deploy's build must not search again because no whole set was fresh and the
    cache's key holds the old code. `npm run space` by hand still reuses identical code only (#828); a search the judge refuses is made."""
    assets, tasks = tmp_path / "assets", tmp_path / "space_tasks.json"
    assets.mkdir()
    searched: list[int] = []
    code, judge = ["made-by"], ["S"]

    def search(_workers):
        searched.append(1)
        (assets / "motion_space.json").write_text(json.dumps({"signature": judge[0]}))
        tasks.write_text("[]")

    def space_stage():
        (assets / "motion_space.json").unlink(missing_ok=True)  # a build worktree holds no product
        tasks.unlink(missing_ok=True)
        runpy.run_module("space", run_name="__main__")

    monkeypatch.setenv("SP2_PRODUCT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SP2_REMAKE", raising=False)
    monkeypatch.delenv("SP2_KEPT_BY_JUDGE", raising=False)
    monkeypatch.setattr(sys, "argv", ["space", "space"])
    monkeypatch.setattr(scene, "ASSETS", assets)
    monkeypatch.setattr(pipeline, "motion_space", search)
    monkeypatch.setattr(pipeline, "tasks_path", lambda: tasks)
    monkeypatch.setattr(pipeline, "unchanged", lambda: False)
    monkeypatch.setattr(signature, "assets_signature", lambda *_: judge[0])
    monkeypatch.setattr(sp, "search_code", lambda: code[0])

    space_stage()
    code[0] = "edited"
    space_stage()
    assert len(searched) == 2  # by hand: other code is searched
    monkeypatch.setenv("SP2_KEPT_BY_JUDGE", "1")
    code[0] = "edited again"
    space_stage()
    assert (
        len(searched) == 2
        and tasks.read_text() == "[]"
        and json.loads((assets / "motion_space.json").read_text())["signature"] == "S"
    )
    judge[0] = "T"  # another rig or SEARCH: nothing kept is accepted
    space_stage()
    assert len(searched) == 3
