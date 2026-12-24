"""source/cloudgreen.py on the Mac: what cloud machines or an earlier ship ran green is not run again by tools/ship.sh, and everything they cannot
vouch for is (in tests/cloud_box.py's repo)."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from source import cloudverdict
from source.cloudplan import digest
from source.cloudverdict import rest
from tests.cloud_box import FILES, MINE, SKIPPED, Repo, slow_file

SELECTED_BY = ("tools/test-one.sh", "tools/node-test.sh", "tests/part.py", "tests/part.mjs")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_only_what_the_session_vouches_for_is_taken_off_the_gate(repo: Repo):
    # (a part's memory is looked at every 0.2 s, and a fast machine is through with an empty test before that)
    repo.write("tests/test_a.py", "import a\nimport time\n\n\ndef test_a():\n    time.sleep(1)\n    assert a.A == 2\n")
    repo.commit("a test of a second")
    assert repo.left() == MINE, "no verdict: everything runs here"
    head = repo.git("rev-parse", "HEAD")
    p = repo.tool("run", "feature", "-j", "2")
    assert p.returncode == 1 and p.stdout.count("RED tests/test_red.py") == 2, p.stdout + p.stderr
    assert repo.git("rev-parse", "HEAD") == head and repo.git("status", "--porcelain") == "", "the checkout stays"
    ran = {r["file"]: r for r in repo.verdict(f"cloud/green-feature-{repo.head()}-1of1")["parts"]}
    assert sorted(ran) == MINE, "the gate's own selection: test_far is not reached"
    assert "assert 2 == 1" in ran["tests/test_red.py"]["tail"]
    assert ran["tests/test_a.py"]["peak"] > 10, "MB"
    assert repo.left() == [SKIPPED, "tests/test_red.py"], "a skipped test and a red one still run here"


@pytest.mark.parametrize(
    ("passed", "skipped", "left"),
    [
        (["f::a", "f::b"], [], []),
        (["f::a"], ["f::c", "f::T::b"], ["f::T::b", "f::c"]),
        ([], ["f::a", "f::b"], ["f"]),
        (["f::a"], ["f::b[x y]"], ["f"]),
        (["f::a"], ["f::b[*]"], ["f"]),
    ],
    ids=["all passed", "some skipped", "all skipped", "a name of two words", "a name that is a pattern"],
)
def test_what_a_machine_skipped_is_left_by_name(passed: list[str], skipped: list[str], left: list[str]):
    """Mutant: any name given to the shell of tools/ship.sh."""
    every = digest([*passed, *skipped])
    assert rest("f", [{"tests": dict.fromkeys(passed, [1.0]), "skipped": skipped, "all": every}]) == left
    assert rest("f", [{"tests": dict.fromkeys(passed, [1.0]), "skipped": skipped, "all": "more"}]) is None
    assert rest("f", [{"rc": 137}, None]) == [], "ship ran all of it"


def test_page_tests_are_judged_too_and_run_again_when_what_they_read_changes(repo: Repo):
    """Mutants: the page tests left out of `ask`; what a page test, or a module it imports, names not looked for in a change."""
    head = "import { test } from 'node:test';\nimport { readFileSync } from 'node:fs';\nconst root = new URL('..', import.meta.url);\n"
    pages = {
        "alone": "test('t', () => {});\n",
        "doc": "test('t', () => { readFileSync(new URL('docs/a.md', root)); });\n",
        "named": "test('t', () => { for (const kind of ['md']) readFileSync(new URL(`docs/a.${kind}`, root)); });\n",
        "helped": "import './help.mjs';\ntest('t', () => {});\n",
        "folder": "test('t', () => { readFileSync(new URL('host/' + 'link.py', root)); });\n",
    }
    for name, body in pages.items():
        repo.write(f"tests/{name}.test.mjs", head + body)
    repo.write("tests/help.mjs", "export const at = '../host';\n")
    for name in ("docs/a.md", "host/link.py", "web/x.js", "c.md"):
        repo.write(name, "")
    repo.commit("page tests")
    p = repo.tool("ask")
    assert "asked for 9 test files" in p.stdout, p.stdout + p.stderr
    repo.work("m1")
    repo.git("fetch", "-q", "origin")
    files = {name: f"tests/{name}.test.mjs" for name in pages}
    base = repo.git("rev-parse", "HEAD")
    for changed, again in (
        ("c.md", []),
        ("docs/a.md", ["doc", "named"]),
        ("host/link.py", ["helped", "folder"]),
        ("tests/help.mjs", ["helped"]),
        ("tests/alone.test.mjs", ["alone"]),
        ("web/x.js", list(pages)),
        ("package-lock.json", list(pages)),
    ):
        repo.write(changed, "// changed\n")
        repo.commit(changed)
        assert repo.tool("left", "feature", *files.values()).stdout.split() == [files[n] for n in again], changed
        repo.git("reset", "-q", "--hard", base)


def test_after_a_rebase_only_what_main_changed_runs_again(repo: Repo):
    repo.tool("run", "feature", "-j", "2")
    repo.git("switch", "-q", "main")
    repo.write("c.py", "C = 1\n")
    repo.write("tests/test_b.py", FILES["tests/test_b.py"] + "    assert b\n")
    repo.commit("main moves")
    repo.git("push", "-q", "origin", "main")
    repo.git("switch", "-q", "feature")
    repo.git("rebase", "-q", "main")
    assert repo.left() == ["tests/test_b.py", SKIPPED, "tests/test_red.py"]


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


def test_a_verdict_that_names_another_commit_is_refused(repo: Repo):
    repo.tool("run", "feature", "-j", "2")
    name = f"cloud/green-feature-{repo.head()}-1of1"
    v = repo.verdict(name)
    v["commit"] = repo.git("rev-parse", "main")
    repo.git("switch", "-q", "--detach")
    repo.write("GREEN.json", json.dumps(v))
    repo.commit("forged")
    repo.git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{name}")
    repo.git("switch", "-q", "feature")
    repo.git("fetch", "-q", "origin")
    p = repo.tool("left", "feature", *MINE)
    assert p.returncode != 0 and "not a verdict on its own parent" in p.stderr


def test_ask_pushes_rewritten_commits_but_not_over_someone_elses(repo: Repo):
    """Mutant: the push bound to origin's tip as just fetched, which every tip is."""
    assert repo.tool("ask").returncode == 0
    repo.git("commit", "-q", "--amend", "-m", "feature, said otherwise")
    assert repo.tool("ask").returncode == 0, "its own commit, rewritten"
    m = repo.machine("m1")
    (m / "b.py").write_text("B = 2  # the fix of another\n")
    subprocess.run(["git", "commit", "-qam", "a fix"], cwd=m, check=True, env=repo.env)
    subprocess.run(["git", "push", "-q", "origin", "HEAD:feature"], cwd=m, check=True, env=repo.env)
    repo.write("a.py", "A = 2  # more\n")
    repo.commit("more")
    p = repo.tool("ask")
    assert p.returncode != 0 and "never had" in p.stderr
    assert repo.git("log", "-1", "--format=%s", "origin/feature") == "a fix"
    repo.git("pull", "-q", "--rebase", "origin", "feature")
    assert repo.tool("ask").returncode == 0, "the way out it names"


def test_what_the_gate_ran_green_is_kept_for_the_next_ship_until_a_change_reaches_it(repo: Repo):
    """12-22 to 12-24, a branch refused for one red file ran all its green ones again. Mutants: `left` without the kept ref (all run
    again), the reach since the kept commit dropped (test_b is not run again)."""
    assert repo.tool("note", "feature", "tests/test_a.py", "tests/test_b.py").returncode == 0
    assert repo.left() == ["tests/test_part.py", "tests/test_red.py"]
    repo.write("b.py", "B = 2  # the fix\n")
    repo.commit("fix")
    assert repo.left() == ["tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]
    assert repo.git("ls-remote", "origin", "refs/ship-green/*") == "", "the gate's own verdict stays on this machine"


def test_a_test_the_cloud_skips_does_not_run_here_again_once_ship_ran_it(repo: Repo):
    """Mutants: the newest verdict looked at alone; ship's older one counted although a change since reaches the file."""
    repo.tool("note", "feature", "tests/test_part.py")
    repo.write("c.py", "C = 1\n")
    repo.commit("something else")
    repo.tool("run", "feature")
    assert repo.left() == ["tests/test_red.py"]
    repo.write("a.py", "A = 2  # more\n")
    repo.commit("more")
    repo.tool("run", "feature")
    assert repo.left() == [SKIPPED, "tests/test_red.py"]


def test_an_older_verdict_is_looked_up_only_when_it_can_leave_less(monkeypatch):
    """What changed since a commit takes seconds to look up on a Mac; since HEAD's own tree, none. Mutant: every judged commit looked up."""
    looked: list[str] = []
    monkeypatch.setattr(
        cloudverdict, "verdicts", lambda branch: [("older", {"files": ["t"]}), ("newer", {"files": ["t"]})]
    )
    monkeypatch.setattr(cloudverdict, "reached_since", lambda tested: looked.append(tested) or frozenset())
    assert cloudverdict.left("feature", ["t"]) == [] and looked == ["newer"]


def test_a_later_ships_verdict_replaces_the_kept_one_and_a_gone_branchs_is_dropped(repo: Repo):
    repo.git("branch", "old")
    repo.tool("note", "old", "tests/test_a.py")
    repo.tool("note", "feature", "tests/test_a.py", "tests/test_b.py")
    repo.git("branch", "-D", "old")
    repo.tool("note", "feature", "tests/test_b.py")
    assert repo.left() == ["tests/test_a.py", "tests/test_part.py", "tests/test_red.py"]
    assert repo.git("for-each-ref", "--format=%(refname)", "refs/ship-green") == "refs/ship-green/feature/gate"


def test_a_divided_file_is_green_only_when_all_its_tests_ran_on_the_commit(repo: Repo):
    """Mutants: a file counted by its records' rc alone (green after the first share); the parts of two commits put together."""
    slow_file(repo)
    long = "tests/test_long.py"
    left = lambda: long in repo.tool("left", "feature", long).stdout
    repo.git("fetch", "-q", "origin")
    first = repo.tool("run", "feature", "--shard", "1/2")
    ran = [r for r in repo.verdict(f"cloud/green-feature-{repo.head()}-1of2")["parts"] if r["file"] == long]
    assert ran and all(r["part"] and r["rc"] == 0 for r in ran), first.stdout + first.stderr
    assert left(), "half of it ran"
    repo.write("c.py", "C = 1\n")
    repo.commit("something else")
    repo.tool("run", "feature", "--shard", "2/2")
    repo.git("fetch", "-q", "origin")
    assert left(), "the other half, on another commit"
    repo.tool("run", "feature", "--shard", "1/2")
    repo.git("fetch", "-q", "origin")
    assert not left()


def test_a_red_run_voids_the_green_ones_before_it_on_any_commit(repo: Repo):
    """What reddens a test need not be something the graph shows, so the last run decides. Mutants: the red run looked at on its own commit only (the
    green one of the commit before still counts); the kept verdict of ship taken as the newest whenever it was given."""
    repo.write(
        "tests/test_b.py", "import glob\n\nimport b\n\n\ndef test_b():\n    assert b.B and not glob.glob('bad*')\n"
    )
    repo.commit("a test that looks at what the folder holds")
    repo.tool("run", "feature")
    repo.tool("note", "feature", "tests/test_b.py")
    assert "tests/test_b.py" not in repo.left()
    repo.write("bad.txt", "")
    repo.commit("the graph sees no test that reads it")
    assert "tests/test_b.py" not in repo.left()
    time.sleep(1)  # git's dates are whole seconds
    assert "RED tests/test_b.py" in repo.tool("run", "feature").stdout
    assert "tests/test_b.py" in repo.left()
    repo.git("rm", "-q", "bad.txt")
    repo.commit("gone again")
    assert "tests/test_b.py" in repo.left(), "nothing ran it since"
    repo.tool("run", "feature")
    assert "tests/test_b.py" not in repo.left()


def test_ask_work_status_left(repo: Repo):
    """The whole way: asked on the Mac, run on machines, read on the Mac; nothing that is green is asked again."""
    slow_file(repo)
    p = repo.tool("ask", "--machines", "2")
    assert p.returncode == 0 and "asked for 5 test files" in p.stdout, p.stdout + p.stderr
    p = repo.tool("status")
    assert p.returncode == 3 and "no machine has it" in p.stdout and "lint not judged" in p.stdout, p.stdout + p.stderr
    p, again = repo.work("m1")
    assert p.returncode == 0 and again == "", p.stdout + p.stderr
    s = repo.tool("status")
    assert s.returncode == 1 and "RED tests/test_red.py" in s.stdout and "assert 2 == 1" in s.stdout, (
        s.stdout + s.stderr
    )
    assert "lint green" in s.stdout and "ship runs the rest here: tests/test_part.py" in s.stdout, s.stdout
    assert repo.left() == [SKIPPED, "tests/test_red.py"]
    assert repo.tool("lint", "feature").returncode == 0
    repo.write("tests/test_red.py", FILES["tests/test_red.py"].replace("== 1", "== 2"))
    repo.commit("the fix")
    assert "asked for 1 test files" in repo.tool("ask").stdout, "not the one of which a machine ran all it can"
    p, _ = repo.work("m2")
    s = repo.tool("status")
    assert s.returncode == 0 and "red [], lint green" in s.stdout, p.stdout + p.stderr + s.stdout


def test_a_fetch_that_lost_to_another_one_is_tried_again_and_an_origin_that_stays_away_is_said_in_a_line(repo: Repo):
    """12-25: `status` died with a traceback when two worktrees of one repository fetched at once. Mutant: git() in place of origin()."""
    repo.tool("ask")
    bin_, fail = repo.dir.parent / "bin", repo.dir.parent / "fail"
    (bin_ / "git").write_text(
        f'#!/bin/sh\nif [ "$1" = fetch ] && [ -s "{fail}" ]; then sed -i.old 1d "{fail}"; echo "error: cannot lock ref" >&2; exit 1; fi\n'
        f'exec "{shutil.which("git")}" "$@"\n'
    )
    (bin_ / "git").chmod(0o755)
    fail.write_text("once\n")
    p = repo.tool("status")
    assert (p.returncode, p.stderr, fail.read_text()) == (3, "", ""), "not finished, as asked"
    fail.write_text("again\n" * 9)
    code = "import sys\nfrom source import cloudgreen, cloudwork\ncloudwork.WAITS = (0, 0)\nsys.exit(cloudgreen.main(sys.argv[1:]))\n"
    for verb in ("status", "ask"):
        p = subprocess.run(
            [sys.executable, "-c", code, verb], cwd=repo.dir, env=repo.env, capture_output=True, text=True
        )
        said = "cloudgreen: `git fetch -q origin` failed 2 times: error: cannot lock ref\n"
        assert (p.returncode, p.stdout, p.stderr) == (4, "", said)


def test_a_commit_that_was_red_by_chance_can_be_asked_again(repo: Repo):
    """Mutants: the shares of the second ask named as those of the first (no machine takes them); a red record that counts for ever."""
    luck = repo.dir.parent / "luck"
    repo.write(
        "tests/test_red.py",
        f"import a\nimport os\n\n\ndef test_luck():\n    assert a.A and os.path.exists({str(luck)!r})\n",
    )
    repo.commit("luck")
    repo.tool("ask")
    assert "see status" in repo.tool("ask").stdout, "what is asked already is not asked twice"
    repo.work("m1")
    assert repo.tool("status").returncode == 1
    luck.touch()
    time.sleep(1)  # an ask is named by its second
    assert "asked for 1 test files" in repo.tool("ask").stdout
    repo.work("m2")
    assert repo.tool("status").returncode == 0
    assert repo.left() == [SKIPPED]


def test_the_push_gates_verdict_holds_for_the_same_commits_on_a_newer_main_only(repo: Repo):
    """Mutants: the verdict bound to the commit's name (a rebase loses it), or to the last commit's message or patch alone."""
    assert repo.tool("lint", "feature").returncode == 1, "nothing judged it"
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 0
    lint = lambda: repo.tool("lint", "feature").returncode
    repo.git("fetch", "-q", "origin")
    assert lint() == 0
    repo.tool("run", "feature")
    repo.git("fetch", "-q", "origin")
    assert lint() == 0, "the tests' verdict stands beside it"
    repo.git("switch", "-q", "main")
    repo.write("c.py", "C = 1\n")
    repo.commit("main moves")
    repo.git("push", "-q", "origin", "main")
    repo.git("switch", "-q", "feature")
    repo.git("rebase", "-q", "main")
    assert lint() == 0, "main moving on does not void it: the queue judges the rebased tree"
    repo.git("commit", "-q", "--amend", "-m", "feature, said otherwise")
    assert lint() == 1, "the gate reads commit messages"
    repo.git("commit", "-q", "--amend", "-m", "feature")
    assert lint() == 0
    repo.write("a.py", "A = 2 \n")
    repo.git("commit", "-qa", "--amend", "-m", "feature")
    assert lint() == 1, "a space"
    repo.write("a.py", "A = 2\n")
    (repo.dir / "a.py").chmod(0o755)
    repo.git("commit", "-qa", "--amend", "-m", "feature")
    assert lint() == 1, "a mode"
    repo.write("ugly.py", "")
    repo.commit("ugly")
    assert lint() == 1, "a commit more"
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 1
    repo.git("fetch", "-q", "origin")
    assert lint() == 1 and "is red" in repo.tool("lint", "feature").stderr
    repo.write("tools/lint.sh", "exit 5\n")
    repo.commit("no test to run (pytest's 5) is a green test file, never a green gate")
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 1


def test_the_push_gate_speaks_for_the_derived_files_of_the_tree_it_ran_on_only(repo: Repo):
    """Mutants: a tree that main moved on taken for the judged one; a red gate taken for a green one."""
    lint = lambda: repo.tool("lint", "feature", "--tree").returncode
    assert lint() == 1, "nothing judged it"
    repo.tool("run", "feature", "--shard", "lint")
    repo.git("fetch", "-q", "origin")
    assert lint() == 0
    repo.git("switch", "-q", "main")
    repo.write("c.py", "C = 1\n")
    repo.commit("main moves")
    repo.git("push", "-q", "origin", "main")
    repo.git("switch", "-q", "feature")
    repo.git("rebase", "-q", "main")
    assert lint() == 1, "nobody has checked what is derived from the two together"
    repo.write("ugly.py", "")
    repo.commit("ugly")
    repo.tool("run", "feature", "--shard", "lint")
    repo.git("fetch", "-q", "origin")
    assert lint() == 1, "red"


def test_the_push_gates_verdict_is_about_every_commit_of_the_branch_and_its_own_patch(repo: Repo):
    """The gate looks at what the commits after BASE change and at what each one says of itself. Mutants: the base it was given not compared (a
    run on the last commit alone counts for the branch); the messages and the patches compared as two lists."""
    lint = lambda: repo.tool("lint", "feature").returncode
    main = repo.git("rev-parse", "origin/main")
    repo.git("commit", "-q", "--allow-empty", "-m", "only words")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 0
    assert lint() == 0, "judged from that base, asked with it"
    repo.git("update-ref", "refs/remotes/origin/main", main)
    repo.git("fetch", "-q", "origin")
    assert lint() == 1, "the branch has a commit that it did not see"
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 0
    repo.git("fetch", "-q", "origin")
    assert lint() == 0
    tree = repo.git("rev-parse", "HEAD^{tree}")
    first = repo.git("commit-tree", "origin/main^{tree}", "-p", "origin/main", "-m", "feature")
    repo.git("reset", "-q", "--hard", repo.git("commit-tree", tree, "-p", first, "-m", "only words"))
    assert lint() == 1, "the same words and the same patch, but the patch is the other commit's"
    first = repo.git("commit-tree", "origin/main^{tree}", "-p", "origin/main", "-m", "only words")
    repo.git("reset", "-q", "--hard", repo.git("commit-tree", tree, "-p", first, "-m", "feature"))
    assert lint() == 1, "the same commits in another order"


def test_the_push_gates_verdict_on_a_stacked_branch_holds_once_the_lower_one_has_landed_as_it_was(repo: Repo):
    """12-25: train-1228, judged on top of train-balance2, had to run the gate again when that was on main. Mutants: the commits below not
    looked for on main; the branch's own commits looked for anywhere in what was judged."""
    lint = lambda: repo.tool("lint", "feature").returncode
    repo.write("c.py", "C = 1\n")
    repo.commit("upper")
    assert repo.tool("run", "feature", "--shard", "lint").returncode == 0
    lower, upper = repo.git("rev-parse", "HEAD~1"), repo.git("rev-parse", "HEAD")

    def landed(*what: str) -> None:
        """origin's main moves on by a commit and `what`; the branch keeps its upper commit."""
        repo.git("switch", "-q", "--detach", "main")
        repo.git("commit", "-q", "--allow-empty", "-m", "another")
        for step in what:
            repo.git(*step.split())
        repo.git("push", "-q", "--force", "origin", "HEAD:main")
        repo.git("switch", "-q", "-C", "feature", "HEAD")
        repo.git("cherry-pick", upper)
        repo.git("fetch", "-q", "origin")

    landed(f"cherry-pick {lower}")
    assert lint() == 0
    landed()
    assert lint() == 1, "the lower commit was dropped"
    landed(f"cherry-pick {lower}", "commit --amend -q -m changed")
    assert lint() == 1, "it landed as something else"
    landed(f"cherry-pick {lower}")
    repo.git("reset", "-q", "--hard", "HEAD~1")
    repo.git("commit", "-q", "--allow-empty", "-m", "never judged")
    assert lint() == 1
    repo.git("reset", "-q", "--hard", upper)
    repo.git("commit", "-q", "--allow-empty", "-m", "one more")
    assert lint() == 1


def test_a_gone_branchs_verdicts_are_removed_and_its_seconds_kept(repo: Repo):
    repo.tool("ask")
    repo.work("m1")
    assert any(v.startswith("feature-") for v in repo.verdicts())
    repo.git("push", "-q", "origin", "--delete", "feature")
    repo.git("switch", "-qc", "feature-2")
    repo.write("b.py", "B = 2  # more\n")
    repo.commit("more")
    p = repo.tool("ask")
    assert p.returncode == 0 and repo.verdicts() == [], p.stdout + p.stderr
    repo.git("fetch", "-q", "origin")
    table = json.loads(repo.git("show", "origin/cloud/gate:seconds.json"))
    assert table["tests/test_b.py"]["s"] > 0 and table["lint"]["peak"] >= 0


def test_a_verdict_of_an_older_version_is_not_counted_and_said(repo: Repo):
    repo.git("switch", "-q", "--detach")
    old = {
        "schema": "sp2.cloudgreen/1",
        "commit": repo.git("rev-parse", "HEAD"),
        "files": {"tests/test_a.py": {"rc": 0}},
    }
    repo.write("GREEN.json", json.dumps(old))
    repo.commit("old")
    repo.git("update-ref", "refs/ship-green/feature/gate", "HEAD")
    repo.git("switch", "-q", "feature")
    p = repo.tool("left", "feature", *MINE)
    assert p.returncode == 0 and p.stdout.split() == MINE and "another version" in p.stderr
