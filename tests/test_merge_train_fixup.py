"""tools/merge-train-fixup.sh: a fixup applies as its own commit to the base it was made for; on a moved base it is STALE and
nothing is merged over it (the train stops). Pure: a throwaway git repository, no network, no simulator."""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "tools" / "merge-train-fixup.sh"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True,
                          text=True, check=True).stdout


def apply(cwd: Path, patch: Path) -> tuple[int, str]:
    r = subprocess.run(["bash", "-c", f'. "{HELPER}"; apply_fixup 9 test "{patch}"'], cwd=cwd, capture_output=True, text=True)
    return r.returncode, r.stderr


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "base")
    (tmp_path / "a.txt").write_text("one\ntwo\nthree\n")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-q", "-m", "base A")
    return tmp_path


def make_patch(repo: Path) -> Path:
    """The fixup: line 2 becomes 'TWO' (made against base A)."""
    (repo / "a.txt").write_text("one\nTWO\nthree\n")
    patch = repo.parent / "fix.patch"
    patch.write_text(git(repo, "diff", "--", "a.txt"))
    git(repo, "checkout", "-q", "--", "a.txt")
    return patch


def test_a_fixup_applies_as_its_own_commit_on_the_base_it_was_made_for(repo):
    patch = make_patch(repo)
    before = git(repo, "rev-list", "--count", "HEAD").strip()
    code, err = apply(repo, patch)
    assert code == 0, err
    assert (repo / "a.txt").read_text() == "one\nTWO\nthree\n"
    assert int(git(repo, "rev-list", "--count", "HEAD")) == int(before) + 1
    assert "merge-train fixup 9" in git(repo, "log", "-1", "--format=%s")


def test_a_fixup_on_a_moved_base_is_stale_and_nothing_is_committed(repo):
    patch = make_patch(repo)
    (repo / "a.txt").write_text("one\nTWO-moved-upstream\nthree\n")  # the base moved: line 2 is no longer the patch's context
    git(repo, "commit", "-q", "-am", "base moved")
    head = git(repo, "rev-parse", "HEAD").strip()
    code, err = apply(repo, patch)
    assert code != 0 and "fixup 9 stale" in err
    assert git(repo, "rev-parse", "HEAD").strip() == head  # no commit over it
    assert (repo / "a.txt").read_text() == "one\nTWO-moved-upstream\nthree\n"  # the file is as the base has it


def test_a_fixup_already_in_place_is_skipped_not_applied_twice(repo):
    patch = make_patch(repo)
    assert apply(repo, patch)[0] == 0
    head = git(repo, "rev-parse", "HEAD").strip()
    code, err = apply(repo, patch)
    assert code == 0 and "already in place" in err
    assert git(repo, "rev-parse", "HEAD").strip() == head
