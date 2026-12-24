"""source/cloudgreen.py: what a cloud session or an earlier ship ran green is not run again by tools/ship.sh, and everything they cannot vouch for is.
A temp repo with its own bare origin; source/, tools/test-one.sh and git are the real ones, `uv` runs this interpreter."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tools/test-one.sh",)
FILES = {
    "a.py": "A = 1\n",
    "b.py": "B = 1\n",
    "tests/test_a.py": "import a\n\n\ndef test_a():\n    assert a.A == 2\n",
    "tests/test_b.py": "import b\n\n\ndef test_b():\n    assert b.B == 2\n",
    "tests/test_red.py": "import a\n\n\ndef test_red():\n    assert a.A == 1\n",
    "tests/test_part.py": "import pytest\n\nimport a\n\n\ndef test_here():\n    assert a.A\n\n\ndef test_mac():\n    pytest.importorskip('no_such_tool')\n",
    "tests/test_far.py": "def test_far():\n    pass\n",
    "tests/conftest.py": "",
    "pyproject.toml": "[tool.pytest.ini_options]\nmarkers = ['timing']\n",
    "uv.lock": "version = 1\n",
}
MINE = ["tests/test_a.py", "tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]


class Repo:
    def __init__(self, tmp: Path):
        self.dir, self.env = tmp / "repo", {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        bin_ = tmp / "bin"
        bin_.mkdir()
        (bin_ / "uv").write_text(f'#!/bin/sh\nshift\nexec "{sys.executable}" -m "$@"\n')
        (bin_ / "uv").chmod(0o755)
        self.env |= {
            "PATH": f"{bin_}{os.pathsep}{self.env['PATH']}",
            "PYTHONPATH": str(self.dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            **{f"GIT_{who}_{what}": "t" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
        }
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(tmp / "origin")], check=True, env=self.env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.dir)], check=True, env=self.env)
        shutil.copytree(ROOT / "source", self.dir / "source", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "core", self.dir / "core", ignore=shutil.ignore_patterns("__pycache__"))
        for name, text in {**FILES, "tools/test-one.sh": (ROOT / "tools/test-one.sh").read_text()}.items():
            self.write(name, text)
        self.commit("base")
        self.git("remote", "add", "origin", str(tmp / "origin"))
        self.git("push", "-q", "-u", "origin", "main")
        self.git("switch", "-qc", "feature")
        self.write("a.py", "A = 2\n")
        self.write("b.py", "B = 2\n")
        self.commit("feature")

    def write(self, name: str, text: str) -> None:
        (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(text)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.dir, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", msg)

    def tool(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "source.cloudgreen", *args],
            cwd=self.dir,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def left(self) -> list[str]:
        self.git("fetch", "-q", "origin")
        p = self.tool("left", "feature", *MINE)
        assert p.returncode == 0, p.stderr
        return p.stdout.split()


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_only_what_the_session_vouches_for_is_taken_off_the_gate(repo: Repo):
    assert repo.left() == MINE, "no verdict: everything runs here"
    head = repo.git("rev-parse", "HEAD")
    p = repo.tool("run", "feature", "-j", "2")
    assert p.returncode == 1 and "RED twice tests/test_red.py" in p.stdout, p.stdout + p.stderr
    assert repo.git("rev-parse", "HEAD") == head and repo.git("status", "--porcelain") == "", "the checkout stays"
    repo.git("fetch", "-q", "origin")
    v = json.loads(repo.git("show", "origin/cloud/green-feature-1of1:GREEN.json"))
    assert sorted(v["files"]) == MINE, "the gate's own selection: test_far is not reached"
    assert "assert 2 == 1" in v["files"]["tests/test_red.py"]["tail"]
    assert repo.left() == ["tests/test_part.py", "tests/test_red.py"], "a skipped test and a red one still run here"


def test_after_a_rebase_only_what_main_changed_runs_again(repo: Repo):
    repo.tool("run", "feature", "-j", "2")
    repo.git("switch", "-q", "main")
    repo.write("c.py", "C = 1\n")
    repo.write("tests/test_b.py", FILES["tests/test_b.py"] + "    assert b\n")
    repo.commit("main moves")
    repo.git("push", "-q", "origin", "main")
    repo.git("switch", "-q", "feature")
    repo.git("rebase", "-q", "main")
    assert repo.left() == ["tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]


@pytest.mark.parametrize("built", ["rtcore/crates/sp2-core/src/lib.rs", "firmware/g474/core/fw_reads.c"])
def test_a_change_to_what_the_emulated_machine_runs_leaves_no_test_that_opens_one_green(repo: Repo, built: str):
    """12-22, a changed daemon turned two emulator files red that the graph said it did not reach. source/affected.py BUILDS leads to them now;
    a file that opens no machine keeps its verdict. Mutant: `builds` dropped from `select`."""
    repo.write("tests/emufix.py", "")
    repo.write(
        "tests/test_opens.py", "import a\nfrom tests import emufix\n\n\ndef test_opens():\n    assert a and emufix\n"
    )
    repo.commit("a test on the emulated machine")
    repo.tool("run", "feature", "-j", "2")
    repo.git("fetch", "-q", "origin")
    files = ["tests/test_a.py", "tests/test_b.py", "tests/test_opens.py"]
    assert repo.tool("left", "feature", *files).stdout.split() == []
    repo.write(built, "// changed\n")
    repo.commit("the daemon or the firmware moves")
    assert repo.tool("left", "feature", *files).stdout.split() == ["tests/test_opens.py"]


def test_two_shards_cover_the_selection_together(repo: Repo):
    for shard in ("1/2", "2/2"):
        repo.tool("run", "feature", "--shard", shard)
    assert repo.left() == ["tests/test_part.py", "tests/test_red.py"]


def test_a_verdict_that_names_another_commit_is_refused(repo: Repo):
    repo.tool("run", "feature", "-j", "2")
    repo.git("fetch", "-q", "origin")
    v = json.loads(repo.git("show", "origin/cloud/green-feature-1of1:GREEN.json"))
    v["commit"] = repo.git("rev-parse", "main")
    repo.git("switch", "-q", "--detach")
    repo.write("GREEN.json", json.dumps(v))
    repo.commit("forged")
    repo.git("push", "-q", "--force", "origin", "HEAD:refs/heads/cloud/green-feature-1of1")
    repo.git("switch", "-q", "feature")
    repo.git("fetch", "-q", "origin")
    p = repo.tool("left", "feature", *MINE)
    assert p.returncode != 0 and "not a verdict on its own parent" in p.stderr


def test_uncommitted_changes_get_no_verdict(repo: Repo):
    repo.write("a.py", "A = 3\n")
    p = repo.tool("run", "feature")
    assert p.returncode != 0 and "uncommitted" in p.stderr


def test_what_the_gate_ran_green_is_kept_for_the_next_ship_until_a_change_reaches_it(repo: Repo):
    """12-22 to 12-24, a branch refused for one red file ran all its green ones again. Mutants: `left` without the kept ref (all run
    again), the reach since the kept commit dropped (test_b is not run again)."""
    assert repo.tool("note", "feature", "tests/test_a.py", "tests/test_b.py").returncode == 0
    assert repo.left() == ["tests/test_part.py", "tests/test_red.py"]
    repo.write("b.py", "B = 2  # the fix\n")
    repo.commit("fix")
    assert repo.left() == ["tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]
    assert repo.git("ls-remote", "origin", "refs/ship-green/*") == "", "the gate's own verdict stays on this machine"


def test_a_later_ships_verdict_replaces_the_kept_one_and_a_gone_branchs_is_dropped(repo: Repo):
    repo.git("branch", "old")
    repo.tool("note", "old", "tests/test_a.py")
    repo.tool("note", "feature", "tests/test_a.py", "tests/test_b.py")
    repo.git("branch", "-D", "old")
    repo.tool("note", "feature", "tests/test_b.py")
    assert repo.left() == ["tests/test_a.py", "tests/test_part.py", "tests/test_red.py"]
    assert repo.git("for-each-ref", "--format=%(refname)", "refs/ship-green") == "refs/ship-green/feature/gate"
