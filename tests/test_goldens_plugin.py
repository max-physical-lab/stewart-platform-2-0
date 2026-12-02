"""tests/goldens.py: the golden fixture skips with the reason on a platform with no records at all, fails on a golden a
platform with records lacks, records with --force-regen, compares exactly after it, and marks the tests that use it
`golden` (for -m golden / -m 'not golden')."""

import pytest

from tests import goldens

pytest_plugins = ["pytester"]

TEST = """
def test_a(golden):
    golden("x", {"digest": "abc"})

def test_b():
    pass
"""


@pytest.fixture
def box(pytester, tmp_path, monkeypatch):
    monkeypatch.setattr(goldens, "DIR", tmp_path / "goldens")  # in-process: the plugin reads this module's DIR
    pytester.makepyfile(test_g=TEST)
    return pytester


def run(box, *args):
    return box.runpytest_inprocess("-p", "tests.goldens", "-p", "no:cacheprovider", *args)


def test_a_platform_with_no_records_skips_with_the_reason(box):
    r = run(box, "-rs")  # (the skip reason is in the -rs summary; the project's addopts do not ask for it)
    r.assert_outcomes(passed=1, skipped=1)
    r.stdout.fnmatch_lines(["*no goldens for*record with --force-regen*"])


def test_a_platform_with_records_fails_on_a_golden_it_lacks(box, tmp_path):
    run(box, "--force-regen").assert_outcomes(passed=2)
    for p in (tmp_path / "goldens").rglob("test_g.x.json"):
        p.unlink()
    r = run(box)
    r.assert_outcomes(passed=1, failed=1)
    r.stdout.fnmatch_lines(["*no golden for*record with --force-regen*"])


def test_regen_records_and_the_record_is_then_compared(box, tmp_path):
    run(box, "--force-regen").assert_outcomes(passed=2)
    assert list((tmp_path / "goldens").rglob("test_g.x.json"))
    run(box).assert_outcomes(passed=2)
    for p in (tmp_path / "goldens").rglob("test_g.x.json"):
        p.write_text('{"digest": "other"}\n')
    r = run(box)
    r.assert_outcomes(passed=1, failed=1)
    r.stdout.fnmatch_lines(["*differs from the * golden*"])


def test_the_users_of_the_fixture_carry_the_marker(box):
    run(box, "--force-regen").assert_outcomes(passed=2)
    run(box, "-m", "golden").assert_outcomes(passed=1, deselected=1)
    run(box, "-m", "not golden").assert_outcomes(passed=1, deselected=1)
