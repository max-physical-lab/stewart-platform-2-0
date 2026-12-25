"""A test never skips silently (docs/pitfalls.md): each skip or xfail a test takes is declared with the `allowed` mark, and tests/allowance.py
judges every run against that mark. These tests run a pytester session with the plugin: an undeclared skip, xfail or module skip fails; a
declared premise or gap passes and is listed."""

from __future__ import annotations

from typing import Any

import pytest

from tests import allowance

pytest_plugins = ["pytester"]

# A pytester session loads the plugin (-p) and runs a file written here as text.
GATE = ["-p", "tests.allowance", "-W", "ignore::pytest.PytestAssertRewriteWarning"]
SKIPS = 'import pytest\n\ndef test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
XFAILS = 'import pytest\n\ndef test_a():\n    pytest.xfail("no premise")\n'
MODULE_SKIP = 'import pytest\n\npytest.importorskip("no_such_package_for_the_gate")\n\ndef test_a():\n    pass\n'
PREMISE = (
    'from tests.allowance import allowed\nimport pytest\n\n@allowed(premise="gate premise")\n'
    'def test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
)
GAP = (
    'from tests.allowance import allowed\nimport pytest\n\n@allowed(gap=1, why="gate gap")\n'
    'def test_a():\n    pytest.importorskip("no_such_package_for_the_gate")\n'
)


def test_an_undeclared_skip_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=SKIPS)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*undeclared skip (*): declare it*"])


def test_an_undeclared_xfail_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=XFAILS)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*undeclared xfail (*): declare it*"])


def test_an_undeclared_module_skip_fails(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_skip_sample=MODULE_SKIP)
    result = pytester.runpytest(*GATE)
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*undeclared module skip (*"])


def test_a_declared_premise_passes_and_is_listed(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowance, "DECLARED", [])  # this run's list only: the outer run's summary must not carry it
    pytester.makepyfile(test_skip_sample=PREMISE)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        [
            "*declared skips and xfails: 1 premises (no issue), 0 gaps*",
            "*premise [[]skip] test_skip_sample.py::test_a: gate premise*",
        ]
    )


def test_a_declared_gap_passes_and_names_its_issue(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allowance, "DECLARED", [])
    pytester.makepyfile(test_skip_sample=GAP)
    result = pytester.runpytest(*GATE)
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(
        [
            "*declared skips and xfails: 0 premises (no issue), 1 gaps*",
            "*gap #1 [[]skip] test_skip_sample.py::test_a: gate gap*",
        ]
    )


def test_allowed_refuses_a_declaration_without_its_reason() -> None:
    bad: dict[str, Any]
    for bad in (
        {},  # neither a premise nor a gap
        {"premise": "x", "gap": 1, "why": "y"},  # both
        {"premise": "x", "why": "y"},  # a premise takes no why
        {"premise": "   "},  # a premise says why
        {"gap": 0, "why": "y"},  # an issue number is positive
        {"gap": 1},  # a gap says why
    ):
        with pytest.raises(ValueError):
            allowance.allowed(**bad)
