"""tools/strict_gate.py and tools/strict_gate_js.py (#473): each check writes its own temp config, so two checks running at once (two
lint runs) never read or delete each other's file. The nested check runs inside the outer checker's call, which is the interleaving
two lint runs produce: the outer config must still hold its own content and exist when the nested check has finished.

certainly_not_strict (the candidate prefilter) is checked against the cases basedpyright strict was run on (2026-12-07, probes).
"""

import json
import subprocess
from pathlib import Path

import pytest

from tools import strict_gate as sg
from tools import strict_gate_js as sgj


def _cfg():
    return {
        "tool": {"basedpyright": {"typeCheckingMode": "basic", "strict": ["a.py"], "reportMissingImports": "error"}}
    }


def _clean(argv):
    return subprocess.CompletedProcess(argv, 0, stdout='{"generalDiagnostics": []}', stderr="")


def test_a_nested_strict_check_leaves_the_outer_config_alone(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        path = Path(kwargs["cwd"]) / argv[argv.index("-p") + 1]
        seen.append((path, json.loads(path.read_text(encoding="utf-8"))["strict"]))
        if len(seen) == 1:
            sg.check(
                ["b.py"], ["b.py"], _cfg()
            )  # another lint run, while this one's checker is still reading its config
            assert json.loads(path.read_text(encoding="utf-8"))["strict"] == ["a.py"]
        return _clean(argv)

    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    sg.check(["a.py"], ["a.py"], _cfg())
    assert [strict for _, strict in seen] == [["a.py"], ["b.py"]]
    assert seen[0][0] != seen[1][0]
    assert not list(Path(sg.ROOT).glob("pyrightconfig.strict.*.tmp.json"))  # removed on every path


def test_a_failing_strict_check_still_removes_its_config(monkeypatch):
    names = []

    def fake_run(argv, **kwargs):
        names.append(Path(kwargs["cwd"]) / argv[argv.index("-p") + 1])
        raise OSError("basedpyright missing")

    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    with pytest.raises(OSError):
        sg.check(["a.py"], ["a.py"], _cfg())
    assert names and not names[0].exists()


def test_a_nested_js_candidate_check_leaves_the_outer_config_alone(monkeypatch):
    seen = []

    def fake_tsc(config):
        path = sgj.ROOT / config
        seen.append((path, json.loads(path.read_text(encoding="utf-8"))["files"]))
        if len(seen) == 1:
            sgj.check_candidates(["web/b.js"], ["web/x.js"])  # the nested run
            assert "web/a.js" in json.loads(path.read_text(encoding="utf-8"))["files"]
        return []

    monkeypatch.setattr(sgj, "tsc", fake_tsc)
    sgj.check_candidates(["web/a.js"], ["web/x.js"])
    assert [files for _, files in seen] == [["web/a.js", "web/x.js"], ["web/b.js", "web/x.js"]]
    assert seen[0][0] != seen[1][0]
    assert not list(Path(sgj.ROOT).glob("tsconfig.strict.*.tmp.json"))


@pytest.mark.parametrize(
    "listed_error,candidate_error,want_rc",
    [
        (False, False, 1),  # (a clean candidate must be listed)
        (False, True, 0),  # (a candidate with an error is not yet required to be listed)
        (True, False, 1),
        (True, True, 1),
    ],
)
def test_main_classifies_both_checks_from_one_tsc_run(
    tmp_path, monkeypatch, capsys, listed_error, candidate_error, want_rc
):
    """Both classifications come from the one stubbed tsc run: a second run would make the call count two."""
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "listed.js").write_text("export const a = 1;\n")
    (tmp_path / "web" / "cand.js").write_text("export const b = 1;\n")
    (tmp_path / "tsconfig.strict.json").write_text(json.dumps({"files": ["web/listed.js"]}))
    monkeypatch.setattr(sgj, "ROOT", tmp_path)
    lines = []
    if listed_error:
        lines.append("web/listed.js(1,1): error TS7006: implicit any")
    if candidate_error:
        lines.append("web/cand.js(1,1): error TS7006: implicit any")
    calls = []

    def fake_tsc(config):
        calls.append(config)
        return list(lines)

    monkeypatch.setattr(sgj, "tsc", fake_tsc)
    assert sgj.main(["web/cand.js"]) == want_rc
    assert len(calls) == 1, calls
    err = capsys.readouterr().err
    assert ("listed but not strict-clean" in err) is listed_error, err
    assert ("passes strict with 0 errors" in err) is (not candidate_error), err


def test_one_run_judges_the_changes_scope_and_the_stale_listed_paths(monkeypatch, capsys):
    """#920: the type check and the strict ratchet were two basedpyright programs side by side. Now one: an error fails anywhere, a
    warning only in a listed (strict) path."""
    runs = []

    def fake_run(argv, **kwargs):
        runs.append(argv[argv.index("--outputjson") + 1 :])
        line = {"start": {"line": 2}}
        found = [
            {"file": str(sg.ROOT / f), "severity": sev, "message": f"{sev} in {f}", "rule": "r", "range": line}
            for f, sev in (
                ("tools/strict_cache.py", "warning"),
                ("tools/pyright_scope.py", "warning"),
                ("tools/lizard.py", "error"),
            )
        ]
        return subprocess.CompletedProcess(argv, 1, stdout=json.dumps({"generalDiagnostics": found}), stderr="")

    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    monkeypatch.setattr(sg.strict_cache, "stale", lambda keys: list(keys))
    monkeypatch.setattr(sg.strict_cache, "store", lambda keys, passed: None)
    cfg = {"tool": {"basedpyright": {}}}
    assert sg.check_types(["tools/strict_cache.py"], ["tools/pyright_scope.py", "tools/lizard.py"], cfg) is True
    assert runs == [["tools/lizard.py", "tools/pyright_scope.py", "tools/strict_cache.py"]]
    out = capsys.readouterr().err
    assert "tools/strict_cache.py is listed but not strict-clean" in out and "tools/lizard.py has type errors" in out
    assert "tools/pyright_scope.py" not in out


def test_all_candidates_are_judged_in_one_basedpyright_run(monkeypatch, capsys):
    """The candidates share one run: over the whole repo there are some 320, and one run each is more than an hour."""
    runs: list[list[str]] = []

    def fake_check(strict, targets, cfg):
        runs.append(targets)
        return {"tools/b.py": ["1: not strict (rule)"]}

    monkeypatch.setattr(sg, "check", fake_check)
    assert sg.check_candidates(["tools/a.py", "tools/b.py", "tools/c.py"], {}) is True
    assert runs == [["tools/a.py", "tools/b.py", "tools/c.py"]]
    err = capsys.readouterr().err
    assert "tools/a.py passes strict" in err and "tools/c.py passes strict" in err and "tools/b.py" not in err


def test_a_basedpyright_that_failed_itself_passes_nothing(monkeypatch):
    monkeypatch.setattr(
        sg.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 3, stdout="{}", stderr="bad config")
    )
    with pytest.raises(SystemExit, match="exit 3"):
        sg.check(["a.py"], ["a.py"], _cfg())


@pytest.mark.parametrize(
    "source",
    [
        "def f(x):\n    return x\n",  # reportMissingParameterType
        "def f(x=1):\n    return x\n",  # a default does not annotate it
        "def f(*args):\n    return args\n",
        "def f(*, k):\n    return k\n",
        "class A:\n    def m(self, x):\n        return x\n",  # a method's other parameters
        "class A:\n    @staticmethod\n    def s(x):\n        return x\n",
        "def outer(a: int) -> int:\n    def inner(b):\n        return b\n    return inner(a)\n",
    ],
)
def test_an_unannotated_parameter_is_certainly_not_strict(source):
    assert sg.certainly_not_strict(source)


@pytest.mark.parametrize(
    "source",
    [
        "def f(_):\n    return 1\n",  # `_` is exempt
        "class A:\n    def m(self) -> int:\n        return 1\n",  # the first parameter of a method is inferred
        "def f(x: int) -> int:\n    return x\n",
        "# type: ignore\ndef f(x):\n    return x\n",  # a comment can hide the diagnostic
        "def f(x):  # pyright: ignore[reportMissingParameterType]\n    return x\n",
        "def f(x:\n",  # does not parse: the checker decides
    ],
)
def test_a_file_that_may_be_strict_clean_is_checked(source):
    assert not sg.certainly_not_strict(source)
