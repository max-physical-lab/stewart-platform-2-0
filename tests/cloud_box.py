"""The sandbox of the cloud verdicts' tests (tests/test_cloudgreen.py, test_cloudwork.py, test_cloud_runner.py): a temp repo with its own bare
origin; source/, tools/test-one.sh with what it runs, node and git are the real ones, `uv` runs this interpreter, and a machine is a clone of
that origin."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
    "tools/lint.sh": "echo judged from $BASE; test ! -e ugly.py\n",
}
REAL = ("tools/test-one.sh", "tools/node-test.sh", "tests/part.py", "tests/part.mjs")
MINE = ["tests/test_a.py", "tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]
SKIPPED = "tests/test_part.py::test_mac"  # what is left of that file once a machine ran it


class Repo:
    def __init__(self, tmp: Path):
        self.dir, self.env = tmp / "repo", {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        bin_ = tmp / "bin"
        bin_.mkdir()
        (bin_ / "uv").write_text(
            f'#!/bin/sh\nshift\n[ "$1" != hwc ] || {{ shift; exec "{Path(sys.executable).parent}/hwc" "$@"; }}\n'
            f'if [ "$1" = python ]; then shift; else set -- -m "$@"; fi\nexec "{sys.executable}" "$@"\n'
        )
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
        for name, text in {**FILES, **{f: (ROOT / f).read_text() for f in REAL}}.items():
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

    def tool(self, *args: str, at: Path | None = None) -> subprocess.CompletedProcess:
        where = at or self.dir
        env = self.env | {"PYTHONPATH": str(where), "CLOUD_MACHINE": where.name}
        return subprocess.run(
            [sys.executable, "-m", "source.cloudgreen", *args], cwd=where, env=env, capture_output=True, text=True
        )

    def machine(self, name: str) -> Path:
        """A clone on the feature branch's commit, as tools/cloud-runner.sh leaves it."""
        where = self.dir.parent / name
        subprocess.run(["git", "clone", "-q", str(self.dir.parent / "origin"), str(where)], check=True, env=self.env)
        subprocess.run(["git", "checkout", "-q", "--detach", "origin/feature"], cwd=where, check=True, env=self.env)
        return where

    def work(self, name: str) -> tuple[subprocess.CompletedProcess, str]:
        """(what a new machine said, when it wants to look again) after it took what it could of what was asked."""
        again = self.dir.parent / f"{name}.again"
        p = self.tool("work", "feature", "--again", str(again), at=self.machine(name))
        return p, again.read_text() if again.exists() else "crashed"

    def verdict(self, name: str) -> dict:
        self.git("fetch", "-q", "origin")
        return json.loads(self.git("show", f"origin/{name}:GREEN.json"))

    def verdicts(self) -> list[str]:
        """The branches of the verdicts at origin, without `cloud/green-`."""
        names = self.git("ls-remote", "--heads", "origin").split()[1::2]
        return sorted(n.split("cloud/green-")[1] for n in names if "cloud/green-" in n)

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")[:9]

    def left(self) -> list[str]:
        self.git("fetch", "-q", "origin")
        p = self.tool("left", "feature", *MINE)
        assert p.returncode == 0, p.stderr
        return p.stdout.split()


def slow_file(repo: Repo, tests: int = 4) -> None:
    """A reached test file, test_long, and a gate that remembers it as long: it is divided."""
    body = "import a\n\n" + "".join(f"\n\ndef test_{i}():\n    assert a.A\n" for i in range(tests))
    repo.write("tests/test_long.py", body)
    repo.commit("a long file")
    ids = {f"tests/test_long.py::test_{i}": [60.0] for i in range(tests)}
    table = {"tests/test_long.py": {"s": 60.0 * tests + 3, "peak": 100, "start": 3.0, "shared": {}, "tests": ids}}
    repo.git("switch", "-q", "--orphan", "gate")
    repo.write("seconds.json", json.dumps(table))
    repo.git("add", "seconds.json")
    repo.git("commit", "-qm", "the table")
    repo.git("push", "-q", "origin", "HEAD:refs/heads/cloud/gate")
    repo.git("switch", "-q", "-f", "feature")
