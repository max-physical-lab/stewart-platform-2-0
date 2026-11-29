"""tools/closure-guard.py: a diff that touches a file of the stamped closure union fails unless it is a stamp day.
Real temp git repos (no mocked git): a deleted or a renamed closure file must fail too, which a closure read from the
working tree alone, or a rename-folding diff, would miss."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from tests.conftest import ROOT

spec = importlib.util.spec_from_file_location("closure_guard", ROOT / "tools" / "closure-guard.py")
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

ROOTS = ("app.py",)


def git(repo: Path, *args: str) -> str:
    env = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *env, *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """main: app.py (a root) -> lib/a.py -> lib/b.py, plus other.py (outside the union); branch `work` forked from it."""
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, "app.py", "from lib import a\n")
    write(tmp_path, "lib/__init__.py", "")
    write(tmp_path, "lib/a.py", "from lib import b\n")
    write(tmp_path, "lib/b.py", "X = 1\n")
    write(tmp_path, "other.py", "Y = 1\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "work")
    return tmp_path


def check(repo: Path, *, stamp_day: bool = False) -> int:
    return guard.run(repo, ROOTS, "main", stamp_day)


def test_a_change_outside_the_union_passes(repo, capsys):
    write(repo, "other.py", "Y = 2\n")
    write(repo, "new.py", "Z = 1\n")  # untracked, not imported
    assert check(repo) == 0
    assert "0 in it" in capsys.readouterr().out


@pytest.mark.parametrize("closure_file", ["app.py", "lib/a.py", "lib/b.py", "lib/__init__.py"])
def test_an_edit_of_a_closure_file_fails_unless_stamp_day(repo, capsys, closure_file):
    write(repo, closure_file, (repo / closure_file).read_text() + "# touched\n")
    assert check(repo) == 1
    assert closure_file in capsys.readouterr().err
    assert check(repo, stamp_day=True) == 0


def test_a_committed_edit_is_in_the_diff_too(repo):
    write(repo, "lib/b.py", "X = 2\n")
    git(repo, "commit", "-q", "-am", "edit")
    assert check(repo) == 1


def test_a_deleted_closure_file_fails(repo, capsys):
    """lib/b.py is gone: the working tree's closure no longer holds it, the merge-base's does."""
    git(repo, "rm", "-q", "lib/b.py")
    write(repo, "lib/a.py", "")  # nothing imports it any more either
    git(repo, "commit", "-q", "-am", "delete b")
    assert check(repo) == 1
    err = capsys.readouterr().err
    assert "lib/b.py" in err
    assert check(repo, stamp_day=True) == 0


def test_a_deleted_closure_file_alone_fails(repo, capsys):
    """Only the delete (an import of it left dangling): the old working-tree closure also kept it out."""
    (repo / "lib/b.py").unlink()
    assert check(repo) == 1
    assert "lib/b.py" in capsys.readouterr().err


def test_a_renamed_closure_file_fails_on_its_old_path(repo, capsys):
    """`git mv` out of the union and re-imported nowhere: a rename-folding diff names only the new path (outside the
    union), the closure of the working tree lacks the old one."""
    write(repo, "lib/a.py", "")  # a.py no longer imports b.py, so the moved file is out of the working-tree closure
    (repo / "elsewhere").mkdir()
    git(repo, "mv", "lib/b.py", "elsewhere/b2.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "move b out")
    assert check(repo) == 1
    assert "lib/b.py" in capsys.readouterr().err


def test_a_file_moved_into_the_union_fails_on_its_new_path(repo, capsys):
    git(repo, "mv", "other.py", "lib/other.py")
    write(repo, "lib/b.py", "from lib import other\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "other joins the union")
    assert check(repo) == 1
    assert "lib/other.py" in capsys.readouterr().err


def test_main_changing_a_closure_file_after_the_fork_is_not_this_branchs_diff(repo):
    git(repo, "checkout", "-q", "main")
    write(repo, "lib/b.py", "X = 99\n")
    git(repo, "commit", "-q", "-am", "someone else's stamp day")
    git(repo, "checkout", "-q", "work")
    write(repo, "other.py", "Y = 3\n")
    assert check(repo) == 0  # the merge-base is the fork point, so main's own edit is not counted against the branch


def test_an_unknown_base_is_an_error_not_a_pass(repo, capsys):
    assert guard.run(repo, ROOTS, "origin/nope", False) == 2
    assert "no merge-base" in capsys.readouterr().err


def test_the_real_union_is_the_stamped_closure(capsys):
    assert guard.main(["--count"]) == 0
    assert int(capsys.readouterr().out) == len(guard.closure(ROOT, guard.ROOTS))
    assert {"source/closure.py", "rl/fit.py"} <= guard.closure(ROOT, guard.ROOTS)
