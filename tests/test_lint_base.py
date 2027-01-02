"""tools/lint.sh never says ok about nothing: no BASE it can resolve (#700: it used to take HEAD), a BASE nothing differs from, or a stage
that died without a verdict (#722)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SELECTED_BY = ("tools/lint.sh", "tools/felix-venv.sh")
LINT = Path(__file__).resolve().parent.parent / "tools" / "lint.sh"
JS_STEPS = ("depcruise", "depcruise-agent", "strict-js", "tsc", "knip", "eslint")


def checkout(tmp_path):
    """(a repo holding only lint.sh, the environment to run it in)."""
    (tmp_path / "tools").mkdir()
    shutil.copy(LINT, tmp_path / "tools" / "lint.sh")
    (tmp_path / "tools" / "core-link.sh").write_text("exit 0\n")  # (a fake repo holds no hwc sources to link)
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


def commit_change(tmp_path, env, relpath, text="x\n"):
    path = tmp_path / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    for args in (
        ["add", relpath],
        ["-c", "user.name=t", "-c", "user.email=t@local", "commit", "-q", "--no-gpg-sign", "-m", "change"],
    ):
        subprocess.run(["git", "-C", str(tmp_path), *args], env=env, check=True, capture_output=True)


def js_steps_run(stderr):
    return [s for s in JS_STEPS if f"lint: {s} ok" in stderr or f"lint: {s} FAILED" in stderr]


def based_on_head(tmp_path, env):
    subprocess.run(["git", "-C", str(tmp_path), "update-ref", "refs/remotes/origin/main", "HEAD"], env=env, check=True)


def stubbed(tmp_path, env, **scripts):
    """`env` with every tool lint.sh calls replaced by one that succeeds, but for those given."""
    bin_dir = tmp_path.parent / f"{tmp_path.name}-bin"
    bin_dir.mkdir()
    for tool in (
        "uv",
        "uvx",
        "npx",
        "node",
    ):  # (node: lint's depcruise-agent step runs tools/depcruise_agent.mjs, which a fake repo does not hold)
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


@pytest.mark.parametrize(
    ("said", "order"),
    [
        ({}, ["js-end", "rust-start", "rust-end", "types-start", "types-end", "rules-start"]),
        (
            {"SP2_LINT_AT_ONCE": "1"},
            ["rules-start-on-4", "rust-start", "types-start", "js-end", "rust-end", "types-end"],
        ),
    ],
    ids=["in turn", "at once"],
)
def test_the_memory_heavy_groups_take_turns_and_every_failure_of_a_tier_is_still_named(tmp_path, said, order):
    """The peak is one group's, not their sum: the JS tools end before the Rust gate starts, the type check before the rule tests. A
    failure of the first group does not hide one of the second. SP2_LINT_AT_ONCE: a machine with the memory for all of them waits for
    none, the tier before included."""
    calls = tmp_path.parent / f"{tmp_path.name}-calls"
    says = lambda *what: " sleep 2; ".join(f'echo {w} >>"{calls}";' for w in what) + " exit 1"
    env = stubbed(
        tmp_path,
        checkout(tmp_path),
        npx=f'case "$*" in *tsc*) sleep 2; {says("js-end")} ;; esac',
        uv=f'case "$*" in *strict_gate.py*) {says("types-start", "types-end")} ;; '
        f'*"-n 4 "*test_repo_rules.py*) {says("rules-start-on-4")} ;; '
        f"*test_repo_rules.py*) {says('rules-start')} ;; esac",
    )
    (tmp_path / "rtcore").mkdir()
    (tmp_path / "rtcore" / "Cargo.toml").write_text("[package]\n")
    (tmp_path / "tools" / "rust_gate.sh").write_text(says("rust-start", "rust-end") + "\n")
    based_on_head(tmp_path, env)
    r = lint(tmp_path, env | {"SP2_LINT_KEEP_GOING": "1"} | said)  # (both tiers of a tree whose first tier fails)
    ran = calls.read_text().split()
    assert (sorted(ran[:3]) + sorted(ran[3:]) if said else ran) == order, r.stderr
    assert "lint: failed: tsc rust basedpyright rules" in r.stderr, r.stderr


def test_a_python_only_diff_runs_no_js_step(tmp_path):
    """The gate that skips must not skip silently past a lint that never ran: ruff's status proves the tiers ran, and no JS step's does."""
    env = stubbed(tmp_path, checkout(tmp_path))
    base = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()
    based_on_head(tmp_path, env)
    commit_change(tmp_path, env, "mod.py")
    r = lint(tmp_path, env | {"BASE": base})  # (CI's merge_group sets BASE: js_changed diffs the same base)
    assert r.returncode == 0 and "lint: ruff ok" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert js_steps_run(r.stderr) == [], r.stderr


@pytest.mark.parametrize(
    "relpath",
    [
        "web/x.js",
        "web/x.mjs",
        "web/x.ts",
        "web/x.html",
        "tests/x.mjs",
        "tests/x.js",
        "tools/x.mjs",
        "tools/x.js",
        "package.json",
        "package-lock.json",
        "tsconfig.json",
        "tsconfig.strict.json",
        "pyproject.toml",
        "uv.lock",
        "eslint.config.mjs",
        "knip.json",
        ".dependency-cruiser.control.cjs",
        ".dependency-cruiser.cjs",
        "tools/strict_gate_js.py",
        "tools/felix-venv.sh",
    ],
)
def test_each_js_trigger_class_runs_every_js_step(tmp_path, relpath):
    env = stubbed(tmp_path, checkout(tmp_path))
    based_on_head(tmp_path, env)
    commit_change(tmp_path, env, relpath)
    r = lint(tmp_path, env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert set(js_steps_run(r.stderr)) == set(JS_STEPS), r.stderr


def test_the_lint_script_itself_is_a_js_trigger(tmp_path):
    env = stubbed(tmp_path, checkout(tmp_path))
    based_on_head(tmp_path, env)
    commit_change(tmp_path, env, "tools/lint.sh", (tmp_path / "tools" / "lint.sh").read_text() + "# a change\n")
    r = lint(tmp_path, env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert set(js_steps_run(r.stderr)) == set(JS_STEPS), r.stderr


def test_an_untracked_file_runs_every_js_step(tmp_path):
    env = stubbed(tmp_path, checkout(tmp_path))
    based_on_head(tmp_path, env)
    (tmp_path / "unseen.txt").write_text(
        "not yet git's business\n"
    )  # (its path is unknown: guessing would skip silently)
    r = lint(tmp_path, env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert set(js_steps_run(r.stderr)) == set(JS_STEPS), r.stderr
