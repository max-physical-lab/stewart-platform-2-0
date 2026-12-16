"""tools/regen.py: the one table of derived files. Its writer, its stale judgement and its one-line message; .gitattributes names exactly its files; the
merge driver keeps a rebase from stopping on them."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tools import regen

ROOT = Path(__file__).resolve().parents[1]

SELECTED_BY = (
    "tools/regen.py",
    ".gitattributes",
)  # (the generators' own files are judged by the lint step, `regen --check`)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """One generator module writing two files under a temp root."""
    mod = type(sys)("fake_regen_gen")
    mod.text = {"a/one.json": "1\n", "two.txt": "2\n"}
    mod.generated = lambda: dict(mod.text)
    monkeypatch.setitem(sys.modules, "fake_regen_gen", mod)
    monkeypatch.setattr(regen, "GENERATORS", (("fake_regen_gen", "a fake"),))
    (tmp_path / "a").mkdir()
    return mod, tmp_path


def test_a_missing_or_different_file_is_stale_and_write_makes_it_current(fake):
    mod, root = fake
    assert regen.stale(root) == ["a/one.json", "two.txt"]  # (missing)
    assert regen.write(root) == ["a/one.json", "two.txt"] and regen.stale(root) == []
    mod.text["two.txt"] = "changed\n"
    assert regen.stale(root) == ["two.txt"] and regen.write(root) == ["two.txt"]
    assert (root / "a/one.json").read_text() == "1\n" and regen.write(
        root
    ) == []  # (an unchanged file is not rewritten)


def test_check_is_one_line_naming_the_files_and_the_command_and_changes_nothing(fake, capsys, monkeypatch):
    _, root = fake
    monkeypatch.setattr(regen, "ROOT", root)
    assert regen.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "a/one.json, two.txt" in out and "sh tools/regen.sh" in out
    assert not (root / "two.txt").exists()


def test_two_generators_may_not_write_one_file(monkeypatch):
    for name in ("fake_regen_a", "fake_regen_b"):
        mod = type(sys)(name)
        mod.generated = lambda: {"same.txt": "x\n"}
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(regen, "GENERATORS", (("fake_regen_a", "a"), ("fake_regen_b", "b")))
    with pytest.raises(AssertionError, match="one owner each"):
        regen.generate()


def test_gitattributes_names_exactly_the_generated_files():
    lines = [x.split() for x in (ROOT / ".gitattributes").read_text().splitlines() if x and not x.startswith("#")]
    assert {x[0] for x in lines if "merge=regen" in x} == set(regen.generate()), (
        "a file in tools/regen.py's table needs a line in .gitattributes"
    )


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def test_the_merge_driver_keeps_a_rebase_from_stopping_on_a_generated_file(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "merge.regen.driver", "true")  # (what `npm run prepare` sets)
    (tmp_path / ".gitattributes").write_text("gen.json merge=regen\n")
    (tmp_path / "gen.json").write_text("[1]\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    git(tmp_path, "checkout", "-qb", "work")
    (tmp_path / "gen.json").write_text("[1, 2]\n")
    git(tmp_path, "commit", "-qam", "work edits it")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "gen.json").write_text("[1, 3]\n")
    git(tmp_path, "commit", "-qam", "main edits it")
    git(tmp_path, "checkout", "-q", "work")
    git(tmp_path, "rebase", "main")  # (without the driver this stops with a conflict)
    assert (
        tmp_path / "gen.json"
    ).read_text() == "[1, 3]\n"  # (the side already there; regen writes the right text after)
