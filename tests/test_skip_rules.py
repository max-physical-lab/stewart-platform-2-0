"""A test never skips on a missing tool (docs/pitfalls.md): importorskip and pytest.skip alike hide a check that did not run.
The only skips allowed are the ones keyed below, each for a premise of the process itself. Split out of test_repo_rules.py (500-line cap)."""

from __future__ import annotations

import ast

from tests.scanfacts import scan
from tests.test_repo_rules import tracked


# The only skips a test may take: a premise of the process itself, not a missing tool (a missing tool or package fails the test with the
# install hint; docs/pitfalls.md). A root process ignores mode bits and read-only directories, so the mode-bit tests cannot be run as root.
ROOT_PREMISE = "the process is root: mode bits and read-only directories do not bind it"
ALLOWED_SKIPS = {
    ("tests/test_assets_pull.py", "test_a_move_that_fails_says_so_and_leaves_the_local_copy_as_it_was"): ROOT_PREMISE,
    ("tests/test_assets_pull.py", "test_a_second_move_that_fails_puts_the_first_back"): ROOT_PREMISE,
    (
        "tests/test_assets_pull.py",
        "test_a_fresh_copy_that_cannot_be_moved_in_here_sends_the_job_to_felix",
    ): ROOT_PREMISE,
    ("tests/test_assets_pull.py", "test_a_refused_take_back_keeps_the_replaced_copy_in_staging"): ROOT_PREMISE,
    (
        "tests/test_assets_pull.py",
        "test_a_cad_out_that_cannot_be_kept_after_the_swap_is_a_warning_and_exit_0",
    ): ROOT_PREMISE,
    ("tests/test_assets_pull_lock.py", "test_a_lock_error_other_than_busy_stops_at_once"): ROOT_PREMISE,
    (
        "tests/test_assets_pull_lock.py",
        "test_a_run_whose_lock_file_cannot_be_opened_is_refused_with_exit_73_and_no_job",
    ): ROOT_PREMISE,
    (
        "tests/test_rtclient_e2e.py",
        "_sp2_daemon_binary",
    ): "no Rust toolchain on this node (felix-run nodes have no cargo): the Rust side is gated by .github/workflows/rtcore.yml and by oscar",
}


def _skips(rel: str, tree: ast.Module) -> list[str]:
    """The functions of one test module that call pytest.skip (a pure function of its text: tests/scanfacts.py caches it by content)."""
    out: set[str] = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for n in ast.walk(fn):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "skip"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "pytest"
            ):
                out.add(fn.name)
    return sorted(out)


def test_no_test_skips_on_a_missing_tool() -> None:
    """pytest.skip hides a missing tool exactly as importorskip hides a package: the test passes with nothing checked. Only the
    ALLOWED_SKIPS sites may skip, each keyed by (file, test) with its reason; an entry whose skip is gone is stale and fails too."""
    files = [f for f in tracked(".py") if f.startswith("tests/")]
    found = {
        (f, name)
        for f, names in scan(__file__, files, _skips, data=("ALLOWED_SKIPS", "ROOT_PREMISE")).items()
        for name in names
    }
    assert found == set(ALLOWED_SKIPS), (
        f"pytest.skip outside ALLOWED_SKIPS (fail with an install hint instead): {sorted(found - set(ALLOWED_SKIPS))}; stale: {sorted(set(ALLOWED_SKIPS) - found)}"
    )
