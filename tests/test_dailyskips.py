"""Line C of the daily report (tools/dailyskips.py): the skips of the last 24 h, from the jobdesk task outputs."""

import gzip

from tools import dailyskips as sk

PYTEST = "\x1b[32m6 passed\x1b[0m, \x1b[33m1 skipped\x1b[0m in 1.41s\n"


def _output(folder, token: str, text: str) -> None:
    (folder / f"{token}.log.gz").write_bytes(gzip.compress(text.encode()))


def test_a_pytest_summary_counts_its_skips_with_the_colour_codes_removed():
    assert sk.skip_count(PYTEST) == 1


def test_a_skipped_mention_without_a_pytest_summary_is_not_a_skip():
    assert sk.skip_count("the scan skipped 3 files in the docs\n") == 0
    assert sk.skip_count("ℹ skipped 0\n") == 0


def test_a_lint_step_reported_as_skipped_is_named():
    text = "lint: rust skipped \nlint: basedpyright skipped: no .py changed since aae9e9dd\n6 passed in 1s\n"
    assert sk.lint_skipped(text) == ["rust", "basedpyright"]


def test_the_window_counts_the_tasks_that_finished_in_it_and_names_their_lanes(tmp_path):
    rows = [
        {"token": "a", "at": 100, "why": "test tests/test_x.py", "where": "oscar"},
        {"token": "old", "at": 10, "why": "test old", "where": "oscar"},  # before the window: not counted
        {"token": "c", "at": 120, "why": "lint", "where": "c5a3087"},
        {"token": "d", "at": 130, "why": "test tests/test_y.py", "where": "oscar"},  # its output is gone
    ]
    _output(tmp_path, "a", PYTEST)
    _output(tmp_path, "c", "lint: rust skipped \n6 passed in 1s\n")
    assert sk.skips(rows, tmp_path, since=50) == {
        "jobs": 3,
        "read": 2,
        "unread": 1,
        "test_skips": 1,
        "lanes": [{"why": "test tests/test_x.py", "node": "oscar", "skipped": 1}],
        "lint_skipped": ["rust on c5a3087"],
    }


def test_the_line_names_the_lanes_the_lint_steps_and_what_was_unread():
    d = {
        "jobs": 3,
        "read": 2,
        "unread": 1,
        "test_skips": 1,
        "lanes": [{"why": "test tests/test_x.py", "node": "oscar", "skipped": 1}],
        "lint_skipped": ["rust on c5a3087"],
    }
    assert sk.line(d) == [
        "C Skips, 24 h: test skips 1 in 1 of 2 read task outputs: test tests/test_x.py on oscar (1); "
        "lint steps skipped 1 (rust on c5a3087); 1 output(s) unread; target 0 undeclared"
    ]
    assert sk.line("not measured: no jobdesk ledger in 24 h") == [
        "C Skips, 24 h: not measured: no jobdesk ledger in 24 h"
    ]


def test_a_clean_day_says_zero_and_nothing_else(tmp_path):
    rows = [{"token": "a", "at": 100, "why": "test tests/test_x.py", "where": "oscar"}]
    _output(tmp_path, "a", "400 passed in 3s\n")
    assert sk.line(sk.skips(rows, tmp_path, since=0)) == [
        "C Skips, 24 h: test skips 0 in 0 of 1 read task outputs; lint steps skipped 0; target 0 undeclared"
    ]
