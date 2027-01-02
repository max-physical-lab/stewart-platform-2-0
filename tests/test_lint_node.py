"""tools/lint.sh's environment step: a checkout without node_modules gets a copy-on-write CLONE of the keyed copy (never a link), so a change to
it here reaches neither the shared copy nor another worktree (stewart-worktree-setup-traps), and one that has a directory missing a tool is told to
`npm ci`, not overwritten (lint speed, #1022)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from tests.test_lint_base import LINT, stubbed

SELECTED_BY = ("tools/lint.sh",)
TOOLS = ("tsc", "eslint", "knip", "depcruise")


def keyed_copy(root: Path) -> Path:
    """A keyed node_modules (what tools/felix-venv.sh ensure-node builds) holding the tools lint.sh needs."""
    nm = root / "keyed" / "node_modules"
    (nm / ".bin").mkdir(parents=True)
    for tool in TOOLS:
        (nm / ".bin" / tool).write_text("#!/bin/sh\n")
        (nm / ".bin" / tool).chmod(0o755)
    (nm / "pkg").mkdir()
    (nm / "pkg" / "index.js").write_text("original\n")
    return root / "keyed"


def checkout(root: Path, keyed: Path) -> tuple[Path, dict[str, str]]:
    repo = root / "repo"
    (repo / "tools").mkdir(parents=True)
    shutil.copy(LINT, repo / "tools" / "lint.sh")
    (repo / "tools" / "core-link.sh").write_text("exit 0\n")  # (a fake repo holds no hwc sources to link)
    (repo / "tools" / "felix-venv.sh").write_text(
        f"#!/bin/sh\necho {keyed}\n"
    )  # (ensure-node: the path of the keyed copy)
    (repo / ".gitignore").write_text("node_modules\n")
    env = {k: v for k, v in os.environ.items() if k != "BASE" and not k.startswith("GIT_")}
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@local", "commit", "-q", "--no-gpg-sign", "-m", "init"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], env=env, check=True)
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"], env=env, check=True)
    (repo / "new.txt").write_text("a change\n")
    return repo, stubbed(repo, env)


def lint(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", "tools/lint.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)


def test_a_checkout_without_node_modules_gets_a_clone_that_changes_nothing_shared(tmp_path: Path) -> None:
    keyed = keyed_copy(tmp_path)
    repo, env = checkout(tmp_path, keyed)
    r = lint(repo, env)
    assert r.returncode == 0 and "cloning the keyed copy" in r.stderr, (r.returncode, r.stdout, r.stderr)
    nm = repo / "node_modules"
    assert nm.is_dir() and not nm.is_symlink() and (nm / ".bin" / "tsc").is_file()
    (nm / "pkg" / "index.js").write_text("changed in this checkout\n")  # what an `npm install` here would do
    (nm / "pkg" / "added.js").write_text("new\n")
    assert (keyed / "node_modules" / "pkg" / "index.js").read_text() == "original\n"
    assert not (keyed / "node_modules" / "pkg" / "added.js").exists()


def test_a_node_modules_directory_that_lacks_a_tool_is_not_replaced(tmp_path: Path) -> None:
    keyed = keyed_copy(tmp_path)
    repo, env = checkout(tmp_path, keyed)
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "mine.txt").write_text("the checkout's own\n")
    r = lint(repo, env)
    assert r.returncode == 2 and "npm ci" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert (repo / "node_modules" / "mine.txt").read_text() == "the checkout's own\n"
