"""tools/test_weaken_check.py (CLAUDE.md §9, convergence): a commit may not weaken a test without its trailer, and a refactor may not change one.

Each case builds a tmp git repo: a base commit, then one commit under test. The one case that must fail is the whole removal of a
test with no trailer.
"""

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from tools.test_weaken_check import violations

PY_BASE = """\
def f():
    return 1


def test_one():
    assert f() == 1


def test_two():
    assert f() == 1
"""


# The gate reads this file too, so the marker text is spliced: a literal skip or ignore marker here would be a skip in the test's own source.
SKIP_LINE = "@pytest.mark." + 'skip(reason="x")'
IGNORE_LINE = "#[" + "ignore]"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo: Path, files: Mapping[str, str | None], msg: str) -> str:
    for path, text in files.items():
        f = repo / path
        if text is None:
            f.unlink()
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, {"tests/test_a.py": PY_BASE, "tests/test_b.py": "def test_b():\n    assert True\n"}, "base")
    return tmp_path


def _under_test(repo: Path, files: Mapping[str, str | None], msg: str) -> list[str]:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, files, msg)
    return violations(base, head, cwd=str(repo))


def test_a_pure_addition_passes(repo):
    text = PY_BASE + "\n\ndef test_three():\n    assert f() == 1\n"
    assert _under_test(repo, {"tests/test_a.py": text}, "add a test") == []


def test_removing_a_whole_test_with_no_trailer_fails(repo):
    text = "def f():\n    return 1\n\n\ndef test_one():\n    assert f() == 1\n"
    msgs = _under_test(repo, {"tests/test_a.py": text}, "drop test_two")
    assert msgs, "a whole removal with no trailer must fail"
    assert "Test-removed" in "\n".join(msgs)
    assert "tests/test_a.py" in "\n".join(msgs)


def test_whole_removal_covered_by_an_existing_test_passes(repo):
    text = "def f():\n    return 1\n\n\ndef test_one():\n    assert f() == 1\n"
    msg = "drop test_two\n\nTest-removed: covered by tests/test_b.py::test_b"
    assert _under_test(repo, {"tests/test_a.py": text}, msg) == []


def test_covered_by_a_missing_path_fails(repo):
    text = "def f():\n    return 1\n\n\ndef test_one():\n    assert f() == 1\n"
    msg = "drop test_two\n\nTest-removed: covered by tests/nope.py::test_x"
    assert _under_test(repo, {"tests/test_a.py": text}, msg)


def test_changed_assertion_with_test_changed_and_issue_passes(repo):
    text = PY_BASE.replace("assert f() == 1\n\n\ndef test_two", "assert f() == 2\n\n\ndef test_two", 1)
    msg = "tolerance from 1 to 2\n\nTest-changed: SC3 new contract (Fixes #1234)"
    assert _under_test(repo, {"tests/test_a.py": text}, msg) == []


def test_changed_assertion_without_an_issue_reference_fails(repo):
    text = PY_BASE.replace("assert f() == 1\n\n\ndef test_two", "assert f() == 2\n\n\ndef test_two", 1)
    msgs = _under_test(repo, {"tests/test_a.py": text}, "tolerance\n\nTest-changed: SC3 new contract")
    assert msgs and "Test-changed" in "\n".join(msgs)


def test_net_fewer_assertions_with_only_test_changed_fails(repo):
    text = "def f():\n    return 1\n\n\ndef test_one():\n    assert f() == 1\n\n\ndef test_two():\n    pass\n"
    msgs = _under_test(repo, {"tests/test_a.py": text}, "drop an assert\n\nTest-changed: why (Refs #9)")
    assert msgs and "Test-removed" in "\n".join(msgs)


def test_added_skip_marker_fails(repo):
    text = PY_BASE.replace("def test_two", SKIP_LINE + "\ndef test_two", 1)
    assert _under_test(repo, {"tests/test_a.py": text}, "skip it")


def test_added_skip_marker_passes_with_test_removed(repo):
    text = PY_BASE.replace("def test_two", SKIP_LINE + "\ndef test_two", 1)
    assert _under_test(repo, {"tests/test_a.py": text}, "skip it\n\nTest-removed: feature gone: legacy path") == []


def test_moving_a_test_to_another_file_passes(repo):
    moved = "def test_two():\n    assert f() == 1\n"
    text = PY_BASE.replace(f"\n\n{moved}", "\n")
    files = {"tests/test_a.py": text, "tests/test_c.py": f"def f():\n    return 1\n\n\n{moved}"}
    assert _under_test(repo, files, "move test_two") == []


def test_renaming_a_test_function_passes(repo):
    text = PY_BASE.replace("def test_two", "def test_renamed")
    assert _under_test(repo, {"tests/test_a.py": text}, "rename") == []


def test_refactor_that_changes_an_assertion_fails_even_with_a_trailer(repo):
    text = PY_BASE.replace("assert f() == 1\n\n\ndef test_two", "assert f() == 2\n\n\ndef test_two", 1)
    msg = "refactor the helper\n\nTest-changed: why (Fixes #1)"
    assert _under_test(repo, {"tests/test_a.py": text}, msg)


def test_refactor_that_only_moves_a_test_passes(repo):
    moved = "def test_two():\n    assert f() == 1\n"
    text = PY_BASE.replace(f"\n\n{moved}", "\n")
    files = {"tests/test_a.py": text, "tests/test_c.py": f"def f():\n    return 1\n\n\n{moved}"}
    assert _under_test(repo, files, "refactor: split the tests") == []


def test_rust_ignore_added_in_a_test_crate_fails(repo):
    base = "#[test]\nfn a() {\n    assert_eq!(1, 1);\n}\n"
    _commit(repo, {"rtcore/crates/x/tests/t.rs": base}, "rust base")
    msgs = _under_test(
        repo, {"rtcore/crates/x/tests/t.rs": base.replace("#[test]", "#[test]\n" + IGNORE_LINE)}, "ignore"
    )
    assert msgs


def test_firmware_check_removed_fails(repo):
    base = "static void t(void) {\n    CHECK(1 == 1);\n    CHECK(2 == 2);\n}\n"
    _commit(repo, {"firmware/g474/test/ut_x.c": base}, "fw base")
    changed = "static void t(void) {\n    CHECK(1 == 1);\n}\n"
    assert _under_test(repo, {"firmware/g474/test/ut_x.c": changed}, "drop a check")


def test_rust_src_assert_outside_a_test_module_is_out_of_scope(repo):
    base = "pub fn f() -> i32 {\n    1\n}\n"
    _commit(repo, {"rtcore/crates/x/src/lib.rs": base}, "src base")
    changed = "pub fn f() -> i32 {\n    1\n}\n\npub fn g() {\n    assert!(true);\n}\n"
    assert _under_test(repo, {"rtcore/crates/x/src/lib.rs": changed}, "x") == []


def test_rust_src_assert_inside_a_cfg_test_module_is_in_scope(repo):
    base = "pub fn f() -> i32 {\n    1\n}\n\n#[cfg(test)]\nmod t {\n    #[test]\n    fn a() {\n        assert!(true);\n    }\n}\n"
    _commit(repo, {"rtcore/crates/x/src/lib.rs": base}, "src base")
    changed = base.replace("        assert!(true);\n", "")
    assert _under_test(repo, {"rtcore/crates/x/src/lib.rs": changed}, "drop the module assert")


def test_a_file_outside_the_scope_is_not_judged(repo):
    base = "def g():\n    assert True\n"
    _commit(repo, {"src/foo.py": base}, "src base")
    assert _under_test(repo, {"src/foo.py": "def g():\n    pass\n"}, "drop a production assert") == []


WRAPPED_BASE = (
    "def test_long():\n"
    "    assert f(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22) == 1\n"
)
WRAPPED = (
    "def test_long():\n"
    "    assert f(\n"
    "        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22\n"
    "    ) == 1\n"
)


def test_a_pure_reformat_of_a_multiline_assert_passes_without_trailer(repo):
    _commit(repo, {"tests/test_wrap.py": WRAPPED_BASE}, "wrap base")
    assert _under_test(repo, {"tests/test_wrap.py": WRAPPED}, "regen: ruff format") == []


def test_a_reformat_that_also_changes_an_assert_value_fails(repo):
    _commit(repo, {"tests/test_wrap.py": WRAPPED_BASE}, "wrap base")
    changed = WRAPPED.replace(") == 1", ") == 2")
    assert _under_test(repo, {"tests/test_wrap.py": changed}, "regen: ruff format")
