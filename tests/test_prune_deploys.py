"""deploy/prune-deploys.sh (#349): after a switch, the releases nothing names go, beyond the newest SP2_DEPLOY_KEEP; every symlink's target
and sp2-live stay. A release is a git worktree of the repo, so it goes with `git worktree remove`."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "prune-deploys.sh"


def _git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_unnamed_releases_beyond_the_newest_go_and_named_ones_stay(tmp_path):
    repo, deploys = tmp_path / "repo", tmp_path / "deploy"
    repo.mkdir()
    deploys.mkdir()
    _git("init", "-q", cwd=repo)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x", cwd=repo)
    names = [f"sp2-{i:012d}" for i in range(7)] + ["sp2-live"]
    for k, n in enumerate(names):
        _git("worktree", "add", "-q", "--detach", str(deploys / n), cwd=repo)
        os.utime(deploys / n, (1_000_000 + k, 1_000_000 + k))  # sp2-…6 newest
    os.symlink("sp2-000000000000", deploys / "real")  # the oldest, named by a service: kept
    os.symlink("sp2-000000000001", deploys / "sim")
    out = subprocess.run(
        ["sh", str(SCRIPT), str(deploys)],
        capture_output=True,
        text=True,
        env={**os.environ, "SP2_DEPLOY_KEEP": "2"},
        check=True,
    )
    left = sorted(p.name for p in deploys.iterdir())
    assert left == [
        "real",
        "sim",
        "sp2-000000000000",
        "sp2-000000000001",
        "sp2-000000000005",
        "sp2-000000000006",
        "sp2-live",
    ], left
    assert out.stdout.count("pruned ") == 3, out.stdout
    assert not any(
        str(deploys / n) in subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout
        for n in ("sp2-000000000002",)
    )
