"""tests/goldens.py: the golden fixture fails (never skips) on a platform with no record, records with --force-regen,
compares exactly after it, and marks the tests that use it `golden` (for -m golden / -m 'not golden')."""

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


def test_a_platform_without_a_record_fails_loudly(box):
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


SHARED_TEST = """
def test_s(golden):
    golden("y", {"digest": "abc"}, shared=True)
"""


def test_a_shared_golden_is_one_record_compared_on_every_platform(pytester, tmp_path, monkeypatch):
    monkeypatch.setattr(goldens, "DIR", tmp_path / "goldens")
    monkeypatch.setattr(
        goldens.float_env, "key", lambda: goldens.float_env.EXACT_ACCELERATE
    )  # the platform that records
    pytester.makepyfile(test_g=SHARED_TEST)
    r = run(pytester)
    r.assert_outcomes(failed=1)
    r.stdout.fnmatch_lines(["*no golden for shared*record with --force-regen where the kernel's numpy twin passes*"])
    run(pytester, "--force-regen").assert_outcomes(passed=1)
    assert [p.parent.name for p in (tmp_path / "goldens").rglob("test_g.y.json")] == ["shared"]
    for key in (
        "darwin-arm64-accelerate",
        "linux-x86_64-openblas",
    ):  # a platform that never recorded it reads the same file
        monkeypatch.setattr(goldens.float_env, "key", lambda key=key: key)
        run(pytester).assert_outcomes(passed=1)
    (tmp_path / "goldens" / "shared" / "test_g.y.json").write_text('{"digest": "other"}\n')
    r = run(pytester)
    r.assert_outcomes(failed=1)
    r.stdout.fnmatch_lines(["*differs from the shared golden*"])


def test_a_shared_golden_is_not_recorded_where_the_twin_is_not_exact(pytester, tmp_path, monkeypatch):
    monkeypatch.setattr(goldens, "DIR", tmp_path / "goldens")
    monkeypatch.setattr(goldens.float_env, "key", lambda: "linux-x86_64-openblas")
    pytester.makepyfile(test_g=SHARED_TEST)
    r = run(pytester, "--force-regen")
    r.assert_outcomes(failed=1)
    r.stdout.fnmatch_lines(["*recorded only where the kernel's numpy twin is exact*"])
    assert not list((tmp_path / "goldens").rglob("*.json"))


def test_the_users_of_the_fixture_carry_the_marker(box):
    run(box, "--force-regen").assert_outcomes(passed=2)
    run(box, "-m", "golden").assert_outcomes(passed=1, deselected=1)
    run(box, "-m", "not golden").assert_outcomes(passed=1, deselected=1)
