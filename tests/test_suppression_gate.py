"""#160: a type suppression names its rule and its reason on its line (tools/suppression_gate.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("suppression_gate", ROOT / "tools" / "suppression_gate.py")
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def _problems(tmp_path, monkeypatch, line: str) -> list[str]:
    (tmp_path / "m.py").write_text(line + "\n", encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    return gate.problems("m.py")


def test_a_suppression_with_its_rule_and_reason_passes(tmp_path, monkeypatch):
    assert (
        _problems(
            tmp_path, monkeypatch, "x = f()  # pyright: ignore[reportArgumentType]  # the stub types it too narrowly"
        )
        == []
    )
    assert (
        _problems(tmp_path, monkeypatch, "y = g()  # type: ignore[arg-type] — numpy's stub misses the overload") == []
    )


def test_a_blanket_or_unexplained_suppression_fails(tmp_path, monkeypatch):
    assert "names no rule" in _problems(tmp_path, monkeypatch, "x = f()  # type: ignore")[0]
    assert "names no rule" in _problems(tmp_path, monkeypatch, "x = f()  # pyright: ignore")[0]
    assert "no reason" in _problems(tmp_path, monkeypatch, "x = f()  # pyright: ignore[reportArgumentType]")[0]
    assert "no reason" in _problems(tmp_path, monkeypatch, "x = f()  # type: ignore[arg-type] --")[0]


def test_a_suppression_inside_a_string_is_not_read(tmp_path, monkeypatch):
    assert _problems(tmp_path, monkeypatch, 's = "# type: ignore"') == []


def test_a_noqa_with_its_code_and_reason_passes(tmp_path, monkeypatch):
    assert _problems(tmp_path, monkeypatch, "x = f()  # noqa: BLE001 the camera's fault, surfaced as fault") == []
    assert _problems(tmp_path, monkeypatch, "x = f()  # noqa: E402 run mode only") == []


def test_a_bare_or_blanket_noqa_fails(tmp_path, monkeypatch):
    assert "no reason" in _problems(tmp_path, monkeypatch, "x = f()  # noqa: BLE001")[0]
    assert "names no rule" in _problems(tmp_path, monkeypatch, "x = f()  # noqa")[0]


def test_the_pending_list_is_empty():
    assert gate.PENDING == set()


def test_a_noqa_after_other_words_is_read(tmp_path, monkeypatch):
    """ruff honours a noqa anywhere in the comment, so a blanket one after a remark must not slip past the gate."""
    assert "names no rule" in _problems(tmp_path, monkeypatch, "x = f()  # a remark  # noqa")[0]
    assert (
        _problems(tmp_path, monkeypatch, "x = f()  # the closure reads the loop's value on purpose  # noqa: B023") == []
    )
