"""source/closure.py code_fingerprint: the stamp of "made by this code" (twin/tessellation.py collision_stamp) ignores what
cannot change what the code does (comments, layout, docstrings, annotations of parameters, returns and locals) and nothing else."""

import pytest

from source import closure
from source.closure import code_fingerprint

BASE = '''\
"""A module."""
from dataclasses import dataclass

@dataclass
class P:
    """Doc."""
    x: float = 1.0

def f(a, b=2, *c, d=3, **e):
    """Doc."""
    y = a + b  # a comment
    z = [y] * 2
    return z
'''

SAME = [
    BASE.replace("# a comment", "# another"),
    BASE.replace('"""A module."""', '"""Another."""').replace('    """Doc."""\n    y', "    y"),
    BASE.replace("def f(a, b=2, *c, d=3, **e):", "def f(a: int, b: int = 2, *c: int, d: int = 3, **e: int) -> list:"),
    BASE.replace("    z = [y] * 2", "    z: list = [y] * 2").replace("    y = a + b", "    y: int = a + b"),
    BASE.replace("    y = a + b  # a comment\n", "\n\n    y   =   (a + b)\n"),
]
DIFFERENT = [
    BASE.replace("a + b", "a - b"),
    BASE.replace("x: float = 1.0", "x: float = 2.0"),
    BASE.replace("x: float = 1.0", "x: int = 1.0"),  # a field's annotation is the dataclass
    BASE.replace("b=2", "b=3"),
    BASE.replace("[y] * 2", "[y] * 3"),
    BASE.replace("def f(", "def g("),
]


@pytest.fixture
def fp(tmp_path, monkeypatch):
    monkeypatch.setattr(closure, "ROOT", tmp_path)

    def of(src: str) -> str:
        (tmp_path / "m.py").write_text(src)
        return code_fingerprint(["m.py"])

    return of


@pytest.mark.parametrize("src", SAME)
def test_what_cannot_change_the_code_leaves_the_stamp(fp, src):
    assert fp(src) == fp(BASE)


@pytest.mark.parametrize("src", DIFFERENT)
def test_what_changes_the_code_changes_the_stamp(fp, src):
    assert fp(src) != fp(BASE)


def test_the_file_name_is_in_it(tmp_path, monkeypatch):
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    (tmp_path / "a.py").write_text(BASE)
    (tmp_path / "b.py").write_text(BASE)
    assert code_fingerprint(["a.py"]) != code_fingerprint(["b.py"])


def test_a_missing_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(closure, "ROOT", tmp_path)
    with pytest.raises(FileNotFoundError):
        code_fingerprint(["nope.py"])


def test_the_generators_stamp_is_of_the_code():
    """collision_stamp reads code_fingerprint(GENERATOR), not the bytes: an annotation in twin/deflection.py is free."""
    import inspect

    from twin import tessellation

    assert "code_fingerprint(GENERATOR)" in inspect.getsource(tessellation.collision_stamp)
