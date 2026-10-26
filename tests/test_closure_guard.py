"""tools/closure-guard.py: a diff that touches a file of the stamped closure union fails unless it is a stamp day."""

import importlib.util

import pytest

from tests.conftest import ROOT

spec = importlib.util.spec_from_file_location("closure_guard", ROOT / "tools" / "closure-guard.py")
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def diff(monkeypatch, touched):
    def fake(*args):
        return ["abc123"] if args[0] == "merge-base" else (touched if args[0] == "diff" else [])
    monkeypatch.setattr(guard, "git", fake)


@pytest.mark.parametrize("closure_file", ["space/scene.py", "source/closure.py", "rl/fit.py"])
def test_a_closure_file_in_the_diff_fails(monkeypatch, capsys, closure_file):
    diff(monkeypatch, [closure_file, "web/main.js"])
    assert guard.main([]) == 1
    assert closure_file in capsys.readouterr().err
    assert guard.main(["--stamp-day"]) == 0


def test_the_web_and_serve_layers_are_outside_the_union(monkeypatch):
    diff(monkeypatch, ["web/main.js", "host/server.py", "source/affected.py", "source/depchange.py", "tools/closure-guard.py", "pyproject.toml"])
    assert guard.main([]) == 0
    assert len(guard.imports(guard.ROOTS)) > 100, "the closure union is the ~155 files the stamps cover"
