"""tools/allowance_gate.py (audit-5): an allowance is judged against BASE, so a commit cannot raise its own limit and pass. New, raised and
shrunk, per allowance format; a file absent at BASE is empty there."""

import pytest

from tools import allowance_gate as ag


def test_a_new_complexity_offender_is_named():
    base = ag.parse("json", '{"a.py::f": {"cc": 18, "stmts": 0}}')
    cur = ag.parse("json", '{"a.py::f": {"cc": 18, "stmts": 0}, "a.py::g": {"cc": 16, "stmts": 0}}')
    assert ag.compare(base, cur) == ["new allowance a.py::g / cc = 16", "new allowance a.py::g / stmts = 0"]


def test_a_raised_complexity_is_named_and_a_shrunk_one_passes():
    base = ag.parse("json", '{"a.py::f": {"cc": 18, "stmts": 54}}')
    assert ag.compare(base, ag.parse("json", '{"a.py::f": {"cc": 19, "stmts": 54}}')) == [
        "a.py::f / cc raised: 18 -> 19"
    ]
    assert ag.compare(base, ag.parse("json", '{"a.py::f": {"cc": 17, "stmts": 50}}')) == []


def test_a_zero_allowance_raised_is_named():
    base = ag.parse("json", '{"a.py::f": {"cc": 18, "stmts": 0}}')
    assert ag.compare(base, ag.parse("json", '{"a.py::f": {"cc": 18, "stmts": 51}}')) == [
        "a.py::f / stmts raised: 0 -> 51"
    ]


def test_an_eslint_suppression_count_is_a_nested_leaf():
    base = ag.parse("json", '{"web/a.js": {"complexity": {"count": 1}}}')
    assert ag.compare(base, ag.parse("json", '{"web/a.js": {"complexity": {"count": 2}}}')) == [
        "web/a.js / complexity / count raised: 1 -> 2"
    ]
    assert ag.compare(base, ag.parse("json", '{"web/a.js": {"max-lines-per-function": {"count": 1}}}')) == [
        "new allowance web/a.js / max-lines-per-function / count = 1"
    ]
    assert ag.compare(base, ag.parse("json", "{}")) == []


def test_a_new_lizard_function_is_named_and_a_removed_one_passes():
    base = ag.parse("lizard", "# comment\nfw/a.c:fn1,fn2\n")
    assert ag.compare(base, ag.parse("lizard", "fw/a.c:fn1,fn2,fn3\n")) == ["new allowance fw/a.c / fn3 = 1"]
    assert ag.compare(base, ag.parse("lizard", "fw/a.c:fn1\n")) == []


def test_a_python_allowed_dict_raised_or_new_is_named():
    base = ag.parse("python", 'ALLOWED = {"a.py": 1}\n')
    assert ag.compare(base, ag.parse("python", 'ALLOWED = {"a.py": 2}\n')) == ["a.py raised: 1 -> 2"]
    assert ag.compare(base, ag.parse("python", 'ALLOWED: dict[str, int] = {"a.py": 1, "b.py": 1}\n')) == [
        "new allowance b.py = 1"
    ]
    assert ag.compare(base, ag.parse("python", 'ALLOWED: dict[str, int] = {"a.py": 0}\n')) == []


def test_a_python_file_without_allowed_is_an_error_not_an_empty_list():
    with pytest.raises(ValueError):
        ag.parse("python", "X = {}\n")


def test_a_non_count_leaf_is_an_error():
    with pytest.raises(ValueError):
        ag.parse("json", '{"a.py::f": {"cc": "18"}}')


def test_every_listed_allowance_file_exists_and_parses_in_the_tree():
    for path, kind in ag.FILES.items():
        assert (ag.ROOT / path).exists(), path
        ag.parse(kind, (ag.ROOT / path).read_text(encoding="utf-8"))
