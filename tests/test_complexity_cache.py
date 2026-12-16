"""tools/complexity_gate.py caches radon's verdict per file by content: the warm answer is the cold one, and an edited file is measured again
(lint speed, #1022). Over a few modules: the gate's own cold run over the repo is lint's."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import complexity_gate

FILES = ["tools/complexity_gate.py", "tools/allowance_gate.py", "tools/suppression_gate.py", "core/paths.py"]


def test_a_warm_measure_is_the_cold_measure_and_runs_radon_on_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SP2_COMPLEXITY_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(complexity_gate, "tracked_python", lambda: FILES)
    cold = complexity_gate.measure()
    ran: list[list[str]] = []
    real = complexity_gate.subprocess.run
    monkeypatch.setattr(
        complexity_gate.subprocess, "run", lambda cmd, *a, **k: (ran.append(cmd), real(cmd, *a, **k))[1]
    )
    assert complexity_gate.measure() == cold
    assert ran == []


def test_an_edited_file_is_measured_again_and_the_answer_is_the_cold_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("def f(x):\n    return x\n")
    (root / "b.py").write_text("def g(x):\n    return x\n")
    monkeypatch.setattr(complexity_gate, "ROOT", root)
    monkeypatch.setattr(complexity_gate, "tracked_python", lambda: ["a.py", "b.py"])
    monkeypatch.setenv("SP2_COMPLEXITY_CACHE", str(tmp_path / "cache"))
    assert complexity_gate.measure() == {}
    branches = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(20))
    (root / "b.py").write_text(f"def g(x):\n{branches}    return x\n")
    warm = complexity_gate.measure()
    assert list(warm) == ["b.py::g"] and warm["b.py::g"]["cc"] >= complexity_gate.CC_LIMIT
    monkeypatch.setenv("SP2_COMPLEXITY_CACHE", str(tmp_path / "other"))  # an empty cache: radon on every file
    assert complexity_gate.measure() == warm
