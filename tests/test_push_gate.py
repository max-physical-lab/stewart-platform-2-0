"""The push gate is mechanical (#712): origin's main takes only a tree `jobdesk lint` passed, whoever read its exit code."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tools/hooks/pre-push", "tools/bootstrap.sh", "package.json")
SHA, ZERO = "a" * 40, "0" * 40


def push(tmp_path, *, remote="origin", url="url", origin=None, ref="refs/heads/main", sha=SHA, lint_rc=1, **env):
    """(the hook's result, what it asked jobdesk) for one pushed ref, with a jobdesk that answers `lint_rc`."""
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    if origin:
        subprocess.run(["git", "-C", str(tmp_path / "repo"), "config", "remote.origin.url", origin], check=True)
    fake = tmp_path / "bin" / "jobdesk"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(
        f'#!/bin/sh\necho "$@" >>"{tmp_path}/asked"\necho "lint has not passed on tree 123: no run of it is on record"\nexit {lint_rc}\n'
    )
    fake.chmod(0o755)
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "SP2_PUSH_UNLINTED"}
    r = subprocess.run(
        ["sh", str(ROOT / "tools/hooks/pre-push"), remote, url],
        input=f"refs/heads/work {sha} {ref} {ZERO}\n",
        cwd=tmp_path / "repo",
        env=base | {"PATH": f"{fake.parent}{os.pathsep}{base['PATH']}"} | env,
        capture_output=True,
        text=True,
    )
    asked = (tmp_path / "asked").read_text() if (tmp_path / "asked").exists() else ""
    return r, asked


def test_an_unlinted_tree_does_not_reach_main_and_the_refusal_says_what_to_run(tmp_path):
    r, asked = push(tmp_path, lint_rc=1)
    assert r.returncode == 1 and asked == f"passed lint {SHA}\n"
    assert "no run of it is on record" in r.stderr and "jobdesk lint" in r.stderr


def test_a_linted_tree_goes(tmp_path):
    r, asked = push(tmp_path, lint_rc=0)
    assert r.returncode == 0 and asked == f"passed lint {SHA}\n"


@pytest.mark.parametrize(
    "theirs, extra, goes", [("b.txt", False, True), ("a.txt", False, False), ("b.txt", True, False)]
)
def test_a_linted_change_replayed_onto_a_moved_main_goes_only_unchanged_and_apart(tmp_path, theirs, extra, goes):
    repo, env = (
        tmp_path / "repo",
        {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "SP2_PUSH_UNLINTED"},
    )
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def git(*args):
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=repo,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(name, line):
        path = repo / name
        path.write_text(path.read_text().replace(line.upper(), line) if path.exists() else line)
        git("add", name)
        git("commit", "-qm", line)
        return git("rev-parse", "HEAD")

    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)
    base = commit("a.txt", "ONE\n2\n3\n4\n5\n6\n7\n8\nNINE\n")
    git("checkout", "-qb", "work")
    linted = commit("a.txt", "one\n")
    git("checkout", "-q", "main")
    main = commit(theirs, "nine\n")
    git("checkout", "-q", "work")
    git("rebase", "-q", "main")
    if extra:
        commit("c.txt", "unlinted\n")
    pushed = git("rev-parse", "HEAD")
    assert base != main != pushed != linted
    fake = tmp_path / "bin" / "jobdesk"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\n[ "$3" = {linted} ]\n')  # lint is on record for the commit before the rebase only
    fake.chmod(0o755)
    r = subprocess.run(
        ["sh", str(ROOT / "tools/hooks/pre-push"), "origin", "url"],
        input=f"refs/heads/work {pushed} refs/heads/main {main}\n",
        cwd=repo,
        env=env | {"PATH": f"{fake.parent}{os.pathsep}{env['PATH']}"},
        capture_output=True,
        text=True,
    )
    assert (r.returncode == 0) is goes, r.stderr


def test_only_origins_main_is_gated(tmp_path):
    for kw in ({"remote": "u@felix:repo"}, {"ref": "refs/heads/scratch"}, {"sha": ZERO}):
        r, asked = push(tmp_path, lint_rc=1, **kw)
        assert r.returncode == 0 and asked == "", kw


@pytest.mark.parametrize(
    "url, gated",
    [
        ("https://github.com/Org/repo.git", True),
        ("ssh://git@github.com/org/repo/", True),
        ("ssh://git@github.com:22/org/repo.git", True),
        ("u@felix:project/org/repo", False),
        ("/tmp/org/repo", False),
    ],
)
def test_a_push_that_names_origins_url_is_gated_whatever_the_transport(tmp_path, url, gated):
    r, asked = push(tmp_path, remote=url, url=url, origin="git@github.com:org/repo.git", lint_rc=1)
    assert (r.returncode, bool(asked)) == ((1, True) if gated else (0, False))


def test_the_bypass_is_logged(tmp_path):
    r, asked = push(tmp_path, lint_rc=1, SP2_PUSH_UNLINTED="jobdesk is down")
    assert r.returncode == 0 and asked == ""
    assert (tmp_path / "repo/.git/push-unlinted.log").read_text().endswith(f"{SHA} jobdesk is down\n")


@pytest.mark.parametrize("hooks, on", [(None, False), ("elsewhere", False), ("tools/hooks", True)])
def test_bootstrap_says_ready_only_in_a_clone_whose_gate_is_on(tmp_path, hooks, on):
    repo, fake = tmp_path / "repo", tmp_path / "bin"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    for name in ("tools/bootstrap.sh", "tools/hooks/pre-push"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, repo / name)
    (repo / "tools" / "core-link.sh").write_text("exit 0\n")  # (no hwc sources to link here)
    fake.mkdir()
    # each succeeds and writes no setting: the products count as fresh, `prepare` did not take; a jobdesk is there (tests/test_bootstrap.py has none)
    for tool in ("uv", "npm", "jobdesk"):
        (fake / tool).write_text("#!/bin/sh\nexit 0\n")
        (fake / tool).chmod(0o755)
    if hooks:
        subprocess.run(["git", "config", "core.hooksPath", hooks], cwd=repo, check=True, env=env)
    r = subprocess.run(
        ["sh", "tools/bootstrap.sh"],
        cwd=repo,
        env=env | {"PATH": f"{fake}{os.pathsep}{env['PATH']}", "SP2_JOBDESK": str(fake / "jobdesk")},
        capture_output=True,
        text=True,
    )
    assert (r.returncode, "bootstrap: ready" in r.stdout, "push gate is off" in r.stderr) == (
        (0, True, False) if on else (1, False, True)
    ), r.stderr


def test_npm_ci_installs_the_hook():
    prepare = json.loads((ROOT / "package.json").read_text())["scripts"]["prepare"]
    assert "git config core.hooksPath tools/hooks" in prepare
    assert os.access(ROOT / "tools/hooks/pre-push", os.X_OK)
