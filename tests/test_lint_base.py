"""tools/lint.sh never says ok about nothing: no BASE it can resolve (#700: it used to take HEAD), a BASE nothing differs from, or a stage
that died without a verdict (#722)."""

import os
import shutil
import subprocess
from pathlib import Path

SELECTED_BY = ("tools/lint.sh", "tools/felix-venv.sh")
LINT = Path(__file__).resolve().parent.parent / "tools" / "lint.sh"


def checkout(tmp_path):
    """(a repo holding only lint.sh, the environment to run it in)."""
    (tmp_path / "tools").mkdir()
    shutil.copy(LINT, tmp_path / "tools" / "lint.sh")
    (tmp_path / ".gitignore").write_text("node_modules\n")
    (tmp_path / "node_modules" / ".bin").mkdir(
        parents=True
    )  # (the environment check of lint.sh: the node tools it runs through npx are there)
    for tool in ("tsc", "eslint", "knip", "depcruise"):
        (tmp_path / "node_modules" / ".bin" / tool).write_text("#!/bin/sh\n")
        (tmp_path / "node_modules" / ".bin" / tool).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "BASE" and not k.startswith("GIT_")}
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@local", "commit", "-q", "--no-gpg-sign", "-m", "init"],
    ):
        subprocess.run(["git", "-C", str(tmp_path), *args], env=env, check=True)
    return env


def lint(tmp_path, env):
    return subprocess.run(["sh", "tools/lint.sh"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)


def stubbed(tmp_path, env, **scripts):
    """`env` with every tool lint.sh calls replaced by one that succeeds, but for those given."""
    bin_dir = tmp_path.parent / f"{tmp_path.name}-bin"
    bin_dir.mkdir()
    for tool in ("uv", "uvx", "npx"):
        (bin_dir / tool).write_text(f"#!/bin/sh\n{scripts.get(tool, 'exit 0')}\n")
        (bin_dir / tool).chmod(0o755)
    return env | {"PATH": f"{bin_dir}{os.pathsep}{env['PATH']}"}


def test_a_checkout_without_origin_main_is_refused_not_passed(tmp_path):
    r = lint(tmp_path, checkout(tmp_path))
    assert r.returncode == 2 and "origin/main" in r.stderr and "BASE" in r.stderr, (r.returncode, r.stdout, r.stderr)


def test_a_clean_checkout_already_in_origin_main_is_refused_and_one_with_a_change_is_judged(tmp_path):
    env = stubbed(tmp_path, checkout(tmp_path))
    subprocess.run(["git", "-C", str(tmp_path), "update-ref", "refs/remotes/origin/main", "HEAD"], env=env, check=True)
    r = lint(tmp_path, env)
    assert r.returncode == 2 and "nothing differs from BASE" in r.stderr, (r.returncode, r.stdout, r.stderr)
    (tmp_path / "new.txt").write_text("a change\n")
    r = lint(tmp_path, env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)


def test_an_untracked_python_file_reaches_the_type_check(tmp_path):
    calls = tmp_path.parent / f"{tmp_path.name}-calls"
    # uv: every argv kept; the scope script answers the files it was given (lint.sh hands its answer to tools/strict_gate.py, which runs basedpyright)
    env = stubbed(
        tmp_path,
        checkout(tmp_path),
        uv=f'echo "$*" >>"{calls}"\ncase "$*" in *pyright_scope.py*) shift 4; echo "$@" ;; esac',
    )
    subprocess.run(["git", "-C", str(tmp_path), "update-ref", "refs/remotes/origin/main", "HEAD"], env=env, check=True)
    (tmp_path / "new.py").write_text("x = 1\n")
    r = lint(tmp_path, env)
    assert (
        r.returncode == 0
        and "run python -I tools/strict_gate.py new.py --scope new.py" in calls.read_text().splitlines()
    ), (
        r.returncode,
        r.stderr,
        calls.read_text(),
    )


def test_a_stage_that_dies_without_a_verdict_fails_the_lint(tmp_path):
    env = stubbed(
        tmp_path, checkout(tmp_path), uvx="kill -9 $PPID"
    )  # (lizard's stage: its shell dies before it writes a status)
    subprocess.run(["git", "-C", str(tmp_path), "update-ref", "refs/remotes/origin/main", "HEAD"], env=env, check=True)
    (tmp_path / "new.txt").write_text("a change\n")
    r = lint(tmp_path, env)
    assert r.returncode == 1 and "lint: failed: lizard" in r.stderr, (r.returncode, r.stdout, r.stderr)
