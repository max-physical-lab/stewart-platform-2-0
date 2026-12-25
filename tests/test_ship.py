"""tools/ship.sh (#1737): ship rebases onto origin/main before regen/lint, so the local gate
judges the rebased tree the merge queue will judge. On a rebase conflict it aborts, restores
the branch and tree as they were, names the conflicting files and exits 1 with nothing pushed.
The temp repo's gh/jobdesk/uv are stubs; the rebase, fetch and push are real git."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tools/ship.sh",)
BASE = "one\n2\n3\n4\n5\n"


def _env(tmp_path: Path) -> dict[str, str]:
    # (SHIP_*: a ship that handed over to main's copy runs this test; inherited, the stub ship would act on that checkout)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SHIP_"))}
    env |= {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{env['PATH']}",
    }
    return env


def _stubs(tmp_path: Path, test_rc: int = 0) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        '#!/bin/sh\ncase "$*" in\n'
        '*"--json url"*) echo "https://example.invalid/pr/1" ;;\n'
        '*"--json body"*) echo "commit titles from --fill" ;;\n'
        '*"pr edit"*) printf "%s\\n" "$@" > "$(dirname "$0")/edit.log" ;;\n'
        "*state*) exit 1 ;;\n"  # no PR yet: ship creates one
        "*) exit 0 ;;\n"
        "esac\n"
    )
    # uv: ruff format rewrites nothing; source.affected reaches one test, or those bin/reaches names. jobdesk: lint passes; `test` logs its
    # arguments and ends with test_rc.
    # source.cloudgreen takes the files named in bin/cloud_green off the ones it is given, or answers with bin/left; `note` logs what ship keeps;
    # `lint` is green when bin/cloud_lint is there, `lint --tree` when bin/cloud_tree is.
    (bin_dir / "uv").write_text(
        '#!/bin/sh\ncase "$*" in\n*source.affected*) cat "$(dirname "$0")/reaches" 2>/dev/null || echo tests/test_x.py ;;\n'
        '*"source.cloudgreen note"*) shift 4; echo "$*" >> "$(dirname "$0")/note.log" ;;\n'
        '*"source.cloudgreen lint"*--tree) [ -f "$(dirname "$0")/cloud_tree" ]; exit ;;\n'
        '*"source.cloudgreen lint"*) [ -f "$(dirname "$0")/cloud_lint" ]; exit ;;\n'
        '*source.cloudgreen*) cat "$(dirname "$0")/left" 2>/dev/null && exit; shift 6; for t in "$@"; do grep -qsx "$t" "$(dirname "$0")/cloud_green" || echo "$t"; done ;;\n'
        "esac\nexit 0\n"
    )
    # test_rc -1: the first `test` fails naming the one reached file, the rerun passes (a load-sensitive test);
    # -5: the first `test` runs nothing in that file (5), the timing task then passes
    first_rc, then_rc = {-1: (1, 0), -5: (5, 0)}.get(test_rc, (test_rc, test_rc))
    (bin_dir / "jobdesk").write_text(
        '#!/bin/sh\nd=$(dirname "$0")\ncase $1 in test|timing) ;; lint) echo lint >> "$d/lint.log"; exit 0 ;; *) exit 0 ;; esac\nprintf "%s\\n" "$*" >> "$d/test.log"\n'
        f'if [ -f "$d/ran" ]; then exit {then_rc}; fi\ntouch "$d/ran"\n'
        f'if [ -f "$d/first_run" ]; then cat "$d/first_run"; exit {first_rc}; fi\n'
        f'[ {first_rc} -eq 0 ] || echo "--- tests/test_x.py: FAILED rc={first_rc} (1 s)"\nexit {first_rc}\n'
    )
    for f in bin_dir.iterdir():
        f.chmod(0o755)


def _ship_scenario(
    tmp_path: Path,
    *,
    feature_text: str,
    main_text: str,
    feature_msg: str = "feature",
    test_rc: int = 0,
    reached: str = "",
    first_run: str = "",
    cloud: str = "",
    reaches: str = "",
    left: str = "",
    page: str = "",
    regen: str = "",
    cloud_lint: bool = False,
    cloud_tree: bool = False,
    node_modules: bool = True,
) -> tuple[subprocess.CompletedProcess, dict, Path]:
    """A work repo whose `feature` branch and origin/main both moved off one base, each changing
    one tracked file (same line = conflict, different lines = clean rebase). Returns (ship's result,
    {feature tip before ship, main tip}, the work repo)."""
    _stubs(tmp_path, test_rc)
    for name, text in {"first_run": first_run, "cloud_green": cloud, "reaches": reaches, "left": left}.items():
        if text:
            (tmp_path / "bin" / name).write_text(text)
    if cloud_lint:
        (tmp_path / "bin/cloud_lint").touch()
    if cloud_tree:
        (tmp_path / "bin/cloud_tree").touch()
    env = _env(tmp_path)
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=env)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=repo,
            env=env,
            check=check,
            capture_output=True,
            text=True,
        )

    def commit(rel: str, text: str, msg: str) -> str:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
        git("add", rel)
        git("commit", "-qm", msg)
        return git("rev-parse", "HEAD").stdout.strip()

    # ship.sh and a regen stub (no-op by default) must be committed: ship refuses a dirty tree, untracked included.
    (repo / "tools").mkdir(exist_ok=True)
    shutil.copy(ROOT / "tools/ship.sh", repo / "tools/ship.sh")
    (repo / "tools/regen.sh").write_text(f"#!/bin/sh\n{regen}exit 0\n")
    commit("file.txt", BASE, "base")
    if reached:
        commit("tests/test_x.py", reached, "the reached test")
    if page:
        commit(page, "", "a page test")
    git("add", "tools/ship.sh", "tools/regen.sh")
    git("commit", "-qm", "ship harness")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "-u", "origin", "main")

    git("switch", "-qc", "feature")
    feature_tip = commit("file.txt", feature_text, feature_msg)
    git("switch", "-q", "main")
    commit("file.txt", main_text, "main moves")
    main_tip = git("rev-parse", "HEAD").stdout.strip()
    git("push", "-q", "origin", "main")
    git("switch", "-q", "feature")
    if node_modules:
        (repo / "node_modules").mkdir()  # (empty: git does not see it)
    # origin has a verdict on this branch and another agent's result; another fetch in this repository holds the lock of the second
    git("push", "-q", str(origin), "HEAD:refs/heads/cloud/green-feature-1of1", "HEAD:refs/heads/review/run-x")
    (repo / ".git/refs/remotes/origin/review").mkdir()
    (repo / ".git/refs/remotes/origin/review/run-x.lock").touch()

    r = subprocess.run(["sh", "tools/ship.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    return r, {"feature": feature_tip, "main": main_tip}, repo


def test_ship_rebases_a_behind_branch_onto_origin_main_before_lint(tmp_path: Path):
    r, tips, repo = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n")
    assert r.returncode == 0 and "https://example.invalid/pr/1" in r.stdout, r.stderr
    env = _env(tmp_path)
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", tips["main"], "HEAD"], cwd=repo, env=env, capture_output=True
    )
    assert ancestor.returncode == 0, "origin/main is not in the shipped history: ship did not rebase"
    assert (repo / "file.txt").read_text() == "ONE\n2\n3\n4\nfive\n"  # both sides' changes, rebased
    verdict = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", "origin/cloud/green-feature-1of1"], cwd=repo, env=env
    )
    assert verdict.returncode == 0, "the branch's cloud verdicts were not fetched: ship would run it all again here"
    assert (
        subprocess.run(["git", "status", "--porcelain"], cwd=repo, env=env, capture_output=True, text=True).stdout == ""
    )


def test_ship_conflicting_rebase_exits_1_with_the_tree_restored(tmp_path: Path):
    r, tips, repo = _ship_scenario(
        tmp_path, feature_text="ONE-feature\n2\n3\n4\n5\n", main_text="ONE-main\n2\n3\n4\n5\n"
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "file.txt" in r.stderr and "conflict" in r.stderr, r.stderr
    env = _env(tmp_path)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, env=env, capture_output=True, text=True
    ).stdout.strip()
    assert head == tips["feature"], "the branch tip moved: a refused ship must leave the tree as it was"
    assert (repo / "file.txt").read_text() == "ONE-feature\n2\n3\n4\n5\n"
    assert (
        subprocess.run(["git", "status", "--porcelain"], cwd=repo, env=env, capture_output=True, text=True).stdout == ""
    )
    assert not (repo / ".git/rebase-merge").exists() and not (repo / ".git/rebase-apply").exists()


def test_ship_refuses_a_checkout_without_node_modules_before_it_does_anything(tmp_path: Path):
    r, tips, repo = _ship_scenario(
        tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text=BASE + "6\n", node_modules=False
    )
    assert r.returncode == 1 and "npm run bootstrap" in r.stderr, r.stderr
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, env=_env(tmp_path), capture_output=True, text=True)
    assert head.stdout.strip() == tips["feature"] and not (tmp_path / "bin/lint.log").exists()


def test_ship_hands_over_to_origin_mains_copy_when_the_branchs_differs(tmp_path: Path):
    """#1784: a branch cut before a ship.sh change holds the old copy; the queue judges with main's rules, so ship runs
    main's copy (here main's adds a line that says so, before anything else it does)."""
    _stubs(tmp_path)
    env = _env(tmp_path)
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=env)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, env=env, check=True, capture_output=True
        )

    (repo / "tools").mkdir()
    (repo / "node_modules").mkdir()
    shipped = (ROOT / "tools/ship.sh").read_text()
    (repo / "tools/ship.sh").write_text(shipped)
    (repo / "tools/regen.sh").write_text("#!/bin/sh\nexit 0\n")
    (repo / "file.txt").write_text(BASE)
    git("add", ".")
    git("commit", "-qm", "base")
    git("remote", "add", "origin", str(origin))
    git("push", "-q", "-u", "origin", "main")
    git("switch", "-qc", "feature")
    (repo / "file.txt").write_text("one\n2\n3\n4\nfive\n")
    git("commit", "-qam", "feature")
    git("switch", "-q", "main")
    (repo / "tools/ship.sh").write_text(shipped.replace("set -u\n", "set -u\necho MAIN-SHIP-COPY >&2\n", 1))
    git("commit", "-qam", "main changes ship.sh")
    git("push", "-q", "origin", "main")
    git("switch", "-q", "feature")

    r = subprocess.run(["sh", "tools/ship.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "https://example.invalid/pr/1" in r.stdout, r.stderr
    assert "shipping with main's" in r.stderr and "MAIN-SHIP-COPY" in r.stderr, r.stderr


def test_ship_puts_the_commits_closing_keywords_into_the_pr_body(tmp_path: Path):
    """#1785: the merge queue closes only what the PR body names; --fill's body has commit titles only, so ship adds
    every closing keyword from the commits, once, and keeps the body it found."""
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        feature_msg="feature\n\nFixes #12\nfixes #12\nRefs #13\nCloses #14",
    )
    assert r.returncode == 0, r.stderr
    edit = (tmp_path / "bin" / "edit.log").read_text()
    assert "commit titles from --fill" in edit
    assert edit.lower().count("fixes #12") == 1 and "Closes #14" in edit and "#13" not in edit, edit


def test_ship_leaves_the_pr_body_alone_without_closing_keywords(tmp_path: Path):
    r, _, _ = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n")
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "bin" / "edit.log").exists()


def test_ship_runs_the_reached_tests_before_pushing(tmp_path: Path):
    r, _, _ = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n")
    assert r.returncode == 0, r.stderr
    assert "tests/test_x.py" in (tmp_path / "bin/test.log").read_text()


def test_ship_leaves_out_what_the_cloud_ran_green(tmp_path: Path):
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text=BASE.replace("5", "five"),
        main_text=BASE.replace("one", "ONE"),
        cloud="tests/test_x.py\n",
        reaches="tests/test_x.py\ntests/test_y.py\n",
    )
    assert r.returncode == 0, r.stderr
    ran = (tmp_path / "bin/test.log").read_text()
    assert "tests/test_x.py" not in ran and "tests/test_y.py" in ran


def test_ship_runs_page_tests_unless_the_cloud_ran_them_green(tmp_path: Path):
    """Mutants: the page tests run whatever was judged; `jobdesk test` called with nothing left to run."""
    changed, main = BASE.replace("5", "five"), BASE.replace("one", "ONE")
    page = "tests/a.test.mjs"
    r, _, _ = _ship_scenario(tmp_path, feature_text=changed, main_text=main, page=page, cloud="tests/test_x.py\n")
    log = tmp_path / "bin/test.log"
    assert r.returncode == 0 and log.read_text().endswith(f"feature {page}\n"), r.stderr
    log.unlink()
    again = tmp_path / "again"
    again.mkdir()
    r, _, _ = _ship_scenario(again, feature_text=changed, main_text=main, page=page, cloud=f"tests/test_x.py\n{page}\n")
    assert r.returncode == 0 and not (again / "bin/test.log").exists(), r.stderr
    assert (again / "bin/note.log").read_text() == f"note feature tests/test_x.py {page}\n"


@pytest.mark.parametrize("cloud_lint", [True, False])
def test_ship_runs_the_push_gate_here_unless_the_cloud_ran_it_green(tmp_path: Path, cloud_lint: bool):
    """Mutants: the cloud's verdict not asked for, or its refusal taken for a pass."""
    changed, main = BASE.replace("5", "five"), BASE.replace("one", "ONE")
    r, _, _ = _ship_scenario(tmp_path, feature_text=changed, main_text=main, cloud_lint=cloud_lint)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "bin/lint.log").exists() is not cloud_lint


@pytest.mark.parametrize("cloud_tree", [True, False])
def test_ship_makes_the_derived_files_unless_the_push_gate_judged_this_very_tree(tmp_path: Path, cloud_tree: bool):
    """The gate checks them and the format; a gate green on these commits on an older main (cloud_lint) says nothing of the files both sides feed.
    Mutants: made again on a judged tree (49 s of the first ship of 12-25); left out for the older verdict."""
    r, _, repo = _ship_scenario(
        tmp_path,
        feature_text=BASE.replace("5", "five"),
        main_text=BASE.replace("one", "ONE"),
        regen="echo 1 >made.json\n",
        cloud_lint=True,
        cloud_tree=cloud_tree,
    )
    assert r.returncode == 0, r.stderr
    log = subprocess.run(
        ["git", "log", "-1", "--format=%s"], cwd=repo, env=_env(tmp_path), capture_output=True, text=True
    )
    assert log.stdout.strip() == ("feature" if cloud_tree else "regen: derived files before merge queue")
    assert not (tmp_path / "bin/lint.log").exists()


TWO_TASKS = "task 1: 1 cpu 1 GB, predicted 9s\ntask 2: 1 cpu 1 GB, predicted 9s\nFAILED tests/test_x.py::test_1\ntask 1 rc=1 on felix: ran 9s\n"


def _kept(tmp_path: Path, test_rc: int, first_run: str) -> str | None:
    """What a ship that reaches test_x and test_y, test_c green from the cloud, keeps for the branch's next ship."""
    _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        test_rc=test_rc,
        first_run=first_run,
        cloud="tests/test_c.py\n",
        reaches="tests/test_c.py\ntests/test_x.py\ntests/test_y.py\n",
    )
    log = tmp_path / "bin/note.log"
    return log.read_text().strip() if log.exists() else None


def test_ship_keeps_the_green_files_of_a_ship_it_refuses(tmp_path: Path):
    """Twice red refuses the ship; the files beside it are green on this tree. Mutants: nothing kept, or the red file kept as green."""
    ended = TWO_TASKS + "task 2 rc=0 on felix: ran 9s\n"
    assert _kept(tmp_path, 1, ended) == "note feature tests/test_c.py tests/test_y.py"


def test_ship_keeps_a_file_that_was_green_on_its_rerun(tmp_path: Path):
    ended = TWO_TASKS + "task 2 rc=0 on felix: ran 9s\n"
    assert _kept(tmp_path, -1, ended) == "note feature tests/test_c.py tests/test_x.py tests/test_y.py"


def test_ship_runs_what_a_cloud_machine_skipped_by_name_and_keeps_no_file_of_a_red_one(tmp_path: Path):
    """jobdesk names what failed as it was given. Mutant: the test's name left on the file's (a red file is kept as green)."""
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        test_rc=1,
        reaches="tests/test_x.py\ntests/test_y.py\ntests/test_z.py\n",
        left="tests/test_x.py::test_1\ntests/test_y.py::T::test_2\ntests/test_z.py::test_3\n",
        first_run="--- tests/test_x.py::test_1: FAILED rc=1 (1 s)\n--- did not run: tests/test_y.py::T::test_2\ntask 1 rc=1 on oscar: ran 1s\n",
    )
    first, again = (tmp_path / "bin/test.log").read_text().splitlines()
    assert first.endswith(" tests/test_x.py::test_1 tests/test_y.py::T::test_2 tests/test_z.py::test_3")
    assert again.endswith(" tests/test_x.py tests/test_y.py") and r.returncode == 1, r.stderr
    assert (tmp_path / "bin/note.log").read_text() == "note feature tests/test_z.py\n"


def test_ship_keeps_nothing_of_a_run_that_broke_off(tmp_path: Path):
    """A task that was sent and never ended: which files it had run is unknown. Mutant: the unended tasks not looked at."""
    assert _kept(tmp_path, 1, TWO_TASKS) is None


def test_ship_keeps_nothing_of_a_run_that_failed_without_a_name(tmp_path: Path):
    assert _kept(tmp_path, 75, "jobdesk: the queue does not answer\n") is None


def test_ship_refuses_a_red_reached_test_with_nothing_pushed(tmp_path: Path):
    """The queue checks lint only: a red test the branch reaches must stop here. Mutant: the test step removed or its rc ignored."""
    r, _, repo = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n", test_rc=1)
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "red" in r.stderr and "nothing was pushed" in r.stderr, r.stderr
    remote = subprocess.run(
        ["git", "ls-remote", "--heads", "origin", "feature"],
        cwd=repo,
        env=_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert remote.stdout == "", "a refused ship pushed the branch"


def test_ship_reruns_a_failed_test_once_and_names_it(tmp_path: Path):
    """A test red once and green on its rerun ships, named on stderr. Mutant: no rerun (the ship refuses)."""
    r, _, _ = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n", test_rc=-1)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "green on its rerun" in r.stderr and "tests/test_x.py" in r.stderr, r.stderr
    runs = (tmp_path / "bin/test.log").read_text().splitlines()
    assert len(runs) == 2 and runs[1].endswith("tests/test_x.py"), runs


def test_ship_reruns_every_file_that_failed_however_its_task_names_it(tmp_path: Path):
    """A task of several files names a red one on a `---` line, a task of one file only in pytest's summary (12-22: one of
    ten red files was rerun, and its green shipped the other nine). Mutant: only the `---` lines read."""
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        test_rc=-1,
        first_run="--- tests/test_a.py: FAILED rc=1 (183 s)\nFAILED tests/test_a.py::test_1\ntask 1 rc=1 on felix: ran 4m\n"
        "task 2 rc=0 on felix: ran 1s\nFAILED tests/test_b.py::test_2[x y] - AssertionError\ntask 3 rc=1 on oscar: ran 9s\n"
        "ERROR tests/test_c.py::test_3\ntask 4 rc=1 on oscar: ran 9s\n",
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    runs = (tmp_path / "bin/test.log").read_text().splitlines()
    assert len(runs) == 2 and runs[1].endswith("tests/test_a.py tests/test_b.py tests/test_c.py"), runs


def test_ship_refuses_a_failed_task_that_names_no_file(tmp_path: Path):
    """What cannot be named cannot be rerun, so another file's green rerun must not ship it. Mutant: the unnamed task skipped."""
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        test_rc=-1,
        first_run="FAILED tests/test_a.py::test_1\ntask 1 rc=1 on felix: ran 4m\nkilled\ntask 2 rc=137 on felix: ran 9s\n",
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "name no test file: 2" in r.stderr and "nothing was pushed" in r.stderr, r.stderr


def test_ship_sends_a_reached_file_of_timing_tests_to_the_timing_task(tmp_path: Path):
    """`jobdesk test` runs no timing test and ends a file of nothing else with 5, so a branch that reached one could never ship."""
    r, _, _ = _ship_scenario(
        tmp_path,
        feature_text="one\n2\n3\n4\nfive\n",
        main_text="ONE\n2\n3\n4\n5\n",
        reached="import pytest\n\npytestmark = pytest.mark.timing  # (why)\n",
    )
    assert r.returncode == 0, r.stderr
    ran = (tmp_path / "bin/test.log").read_text().splitlines()
    assert "timing tests/test_x.py" in ran
    assert not any(line.startswith("test ") and "tests/test_x.py" in line for line in ran)


def test_ship_sends_a_reached_file_that_ran_nothing_to_the_timing_task(tmp_path: Path):
    """A file whose tests are marked timing one by one (no pytestmark) ends `jobdesk test` with 5; it goes to the
    timing task instead of refusing the ship. Mutant: rc 5 counted red (the ship refuses)."""
    r, _, _ = _ship_scenario(tmp_path, feature_text="one\n2\n3\n4\nfive\n", main_text="ONE\n2\n3\n4\n5\n", test_rc=-5)
    assert r.returncode == 0, (r.stdout, r.stderr)
    ran = (tmp_path / "bin/test.log").read_text().splitlines()
    assert ran[-1] == "timing tests/test_x.py", ran
    assert not any("one rerun" in line for line in ran), ran
