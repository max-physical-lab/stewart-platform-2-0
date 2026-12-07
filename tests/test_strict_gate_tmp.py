"""tools/strict_gate.py and tools/strict_gate_js.py (#473): each check writes its own temp config, so two checks running at once (two
lint runs) never read or delete each other's file. The nested check runs inside the outer checker's call, which is the interleaving
two lint runs produce: the outer config must still hold its own content and exist when the nested check has finished."""

import json
import subprocess
from pathlib import Path

from tools import strict_gate as sg
from tools import strict_gate_js as sgj


def _cfg():
    return {"tool": {"basedpyright": {"typeCheckingMode": "basic", "strict": ["a.py"], "reportMissingImports": "error"}}}


def _clean(argv):
    return subprocess.CompletedProcess(argv, 0, stdout='{"generalDiagnostics": []}', stderr="")


def test_a_nested_strict_check_leaves_the_outer_config_alone(monkeypatch):
    seen = []

    def fake_run(argv, cwd, capture_output, text):
        path = Path(cwd) / argv[argv.index("-p") + 1]
        seen.append((path, json.loads(path.read_text(encoding="utf-8"))["strict"]))
        if len(seen) == 1:
            sg.check(["b.py"], ["b.py"], _cfg())  # another lint run, while this one's checker is still reading its config
            assert json.loads(path.read_text(encoding="utf-8"))["strict"] == ["a.py"]
        return _clean(argv)

    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    sg.check(["a.py"], ["a.py"], _cfg())
    assert [strict for _, strict in seen] == [["a.py"], ["b.py"]]
    assert seen[0][0] != seen[1][0]
    assert not [p for p in Path(sg.ROOT).glob("pyrightconfig.strict.*.tmp.json")]  # removed on every path


def test_a_failing_strict_check_still_removes_its_config(monkeypatch):
    names = []

    def fake_run(argv, cwd, capture_output, text):
        names.append(Path(cwd) / argv[argv.index("-p") + 1])
        raise OSError("basedpyright missing")

    monkeypatch.setattr(sg.subprocess, "run", fake_run)
    try:
        sg.check(["a.py"], ["a.py"], _cfg())
    except OSError:
        pass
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
    assert not [p for p in Path(sgj.ROOT).glob("tsconfig.strict.*.tmp.json")]
