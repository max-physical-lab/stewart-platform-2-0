"""tools/regression_test_check.py (#156): a fix commit that changes production code needs a test change or a No-test trailer.
The rule is tested on commits built in a real git repo, and on the pure judge with the same commits."""

import subprocess

import pytest

from tools import regression_test_check as rtc


def fake(message, files, sha="a" * 40):
    return rtc.Commit(sha, message.splitlines()[0], message, tuple(files))


def test_a_fix_with_production_change_and_no_test_is_named():
    v = rtc.violation(fake("Fix crash\n\nFixes #12", ["host/x.py"]))
    assert v and "Fixes #N" in v and "host/x.py" in v and v.startswith("aaaaaaaaaaaa")


def test_a_fix_that_changes_a_test_passes():
    assert rtc.violation(fake("Fix crash\n\nFixes #12", ["host/x.py", "tests/test_x.py"])) is None


def test_a_root_level_test_file_counts_as_a_test():
    assert rtc.violation(fake("Fix\n\nFixes #1", ["tools/t.py", "tests/__init__.py"])) is None
    assert rtc.violation(fake("Fix\n\nFixes #1", ["web/a.js", "web/a.test.mjs"])) is None


def test_rust_integration_tests_and_firmware_unit_tests_count_as_tests():
    # #1681's fix touched only rtcore/crates/sp2-daemon/tests/daemon_e2e.rs and was refused as "production code with no test"
    assert rtc.violation(fake("Fix\n\nFixes #1", ["rtcore/crates/sp2-daemon/tests/daemon_e2e.rs"])) is None
    assert rtc.violation(fake("Fix\n\nFixes #1", ["firmware/g474/core/a.c", "firmware/g474/test/ut_admit.c"])) is None
    assert rtc.violation(fake("Fix\n\nFixes #1", ["rtcore/crates/sp2-core/src/engine/tick.rs"])) is not None


def test_docs_and_markdown_are_not_production():
    assert rtc.violation(fake("Doc\n\nFixes #1", ["docs/a.md", "README.md", "tests/readme.txt"])) is None


def test_a_no_test_trailer_with_a_reason_passes_and_an_empty_one_does_not():
    assert rtc.violation(fake("Fix\n\nFixes #1\n\nNo-test: pure config, covered by lint", ["package.json"])) is None
    assert rtc.violation(fake("Fix\n\nFixes #1\n\nNo-test:   ", ["package.json"])) is not None


def test_a_commit_without_fixes_is_not_judged():
    assert rtc.violation(fake("Refactor the lane", ["host/x.py"])) is None


def test_fixes_must_name_an_issue_number():
    assert rtc.violation(fake("Fixes the lane", ["host/x.py"])) is None


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "host").mkdir()
    (tmp_path / "host" / "x.py").write_text("a = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _commit(repo, name, body, files):
    for f, text in files.items():
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", name, "-m", body)
    return _git(repo, "rev-parse", "HEAD")


def test_the_range_check_finds_the_uncovered_fix_and_passes_the_covered_one(repo, capsys):
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, "fix A", "Fixes #1", {"host/x.py": "a = 2\n"})  # no test: named
    _commit(repo, "fix B", "Fixes #2", {"host/x.py": "a = 3\n", "tests/test_x.py": "def test_x():\n    pass\n"})
    head = _git(repo, "rev-parse", "HEAD")
    import os

    cwd = os.getcwd()
    os.chdir(repo)
    try:
        assert rtc.main([base, head]) == 1
        err = capsys.readouterr().err
        assert "fix A" in err and "fix B" not in err
    finally:
        os.chdir(cwd)


def test_an_empty_range_passes(repo, capsys):
    import os

    head = _git(repo, "rev-parse", "HEAD")
    cwd = os.getcwd()
    os.chdir(repo)
    try:
        assert rtc.main([head, head]) == 0
    finally:
        os.chdir(cwd)


def test_ci_definitions_lockfiles_and_prose_are_not_production_code():
    for path in (".github/workflows/lint.yml", "uv.lock", "package-lock.json", "README.md", "docs/process/01-a.jpg"):
        assert not rtc.is_production(path), path
    for path in ("host/server.py", "tools/lane.sh", "web/control/main.js", "pyproject.toml"):
        assert rtc.is_production(path), path
