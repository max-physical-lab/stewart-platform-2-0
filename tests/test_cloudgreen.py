"""source/cloudgreen.py: what cloud machines or an earlier ship ran green is not run again by tools/ship.sh, and everything they cannot vouch for is.
A temp repo with its own bare origin; source/, tests/part.py, tools/test-one.sh and git are the real ones, `uv` runs this interpreter, and a
machine is a clone of that origin."""

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parent.parent
SELECTED_BY = ("tools/test-one.sh", "tests/part.py")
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
MINE = ["tests/test_a.py", "tests/test_b.py", "tests/test_part.py", "tests/test_red.py"]


class Repo:
    def __init__(self, tmp: Path):
        self.dir, self.env = tmp / "repo", {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        bin_ = tmp / "bin"
        bin_.mkdir()
        (bin_ / "uv").write_text(
            f'#!/bin/sh\nshift\nif [ "$1" = python ]; then shift; else set -- -m "$@"; fi\nexec "{sys.executable}" "$@"\n'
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
        for name, text in {
            **FILES,
            **{f: (ROOT / f).read_text() for f in ("tools/test-one.sh", "tests/part.py")},
        }.items():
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


def test_uncommitted_changes_get_no_verdict(repo: Repo):
    repo.tool("ask")
    m = repo.machine("m1")
    for where in (repo.dir, m):
        (where / "a.py").write_text("A = 3\n")
    for p in (repo.tool("run", "feature"), repo.tool("work", "feature", "--again", str(m / "again"), at=m)):
        assert p.returncode != 0 and "uncommitted" in p.stderr
    assert repo.verdicts() == []


@pytest.mark.parametrize("how", ["changes a file", "commits"])
def test_a_checkout_that_changed_while_it_ran_gets_no_verdict(repo: Repo, how: str):
    """Mutant: the checkout looked at before the run only (the verdict is about a commit that nobody ran whole)."""
    act = (
        "open('b.py', 'a').write('# more')"
        if how == "changes a file"
        else "os.system('git commit -q --allow-empty -m more')"
    )
    repo.write("tests/test_a.py", f"import os\n\nimport a\n\n\ndef test_a():\n    assert a.A\n    {act}\n")
    repo.commit("a run that does more than run")
    p = repo.tool("run", "feature")
    assert p.returncode != 0 and "the checkout changed while" in p.stderr, p.stdout + p.stderr
    assert repo.verdicts() == []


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


def test_a_later_ships_verdict_replaces_the_kept_one_and_a_gone_branchs_is_dropped(repo: Repo):
    repo.git("branch", "old")
    repo.tool("note", "old", "tests/test_a.py")
    repo.tool("note", "feature", "tests/test_a.py", "tests/test_b.py")
    repo.git("branch", "-D", "old")
    repo.tool("note", "feature", "tests/test_b.py")
    assert repo.left() == ["tests/test_a.py", "tests/test_part.py", "tests/test_red.py"]
    assert repo.git("for-each-ref", "--format=%(refname)", "refs/ship-green") == "refs/ship-green/feature/gate"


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
    assert "lint green" in s.stdout and "ship runs it here: tests/test_part.py" in s.stdout, s.stdout
    assert repo.left() == ["tests/test_part.py", "tests/test_red.py"]
    assert repo.tool("lint", "feature").returncode == 0
    repo.write("tests/test_red.py", FILES["tests/test_red.py"].replace("== 1", "== 2"))
    repo.commit("the fix")
    assert "asked for 1 test files" in repo.tool("ask").stdout, "not the one of which a machine ran all it can"
    p, _ = repo.work("m2")
    s = repo.tool("status")
    assert s.returncode == 0 and "red [], lint green" in s.stdout, p.stdout + p.stderr + s.stdout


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
    assert repo.left() == ["tests/test_part.py"]


def test_two_machines_run_each_share_once(repo: Repo):
    slow_file(repo, tests=12)
    repo.tool("ask", "--machines", "2")
    names = ["m1", "m2"]
    with ThreadPoolExecutor(2) as pool:
        said = list(pool.map(repo.work, names))
    took = [line.split()[2] for p, _ in said for line in p.stdout.splitlines() if "cloudgreen: took" in line]
    shares = (
        json.loads(repo.git("show", "origin/cloud/gate:plans/" + repo.git("rev-parse", "HEAD") + ".json"))["shares"]
        if repo.git("fetch", "-q", "origin") == ""
        else []
    )
    assert len(shares) > 2 and len(took) == len(set(took)) == len(shares), [p.stdout + p.stderr for p, _ in said]
    assert repo.tool("status").returncode == 1, "test_red"


def test_the_server_gives_a_share_to_one_of_two_machines_that_saw_it_free(repo: Repo):
    """Mutant: the claim pushed whatever the share's branch is (both run it)."""
    repo.tool("ask")
    code = (
        "import os\nfrom source.cloudwork import Taker, git\nof = ('feature', git('rev-parse', 'HEAD').strip())\nfirst, second = Taker(*of), Taker(*of)\n"
        "now, before = second.seen, [first.seen()]\nsecond.seen = lambda: before.pop() if before else now()\n"
        "print(first.take() is not None)\nos.environ['CLOUD_MACHINE'] = 'm2'\nprint(second.take())\n"
    )
    m = repo.machine("m1")
    env = repo.env | {"PYTHONPATH": str(m)}
    p = subprocess.run([sys.executable, "-c", code], cwd=m, env=env, capture_output=True, text=True)
    assert p.stdout.endswith("True\nNone\n"), p.stdout + p.stderr


def test_a_share_whose_machine_died_is_taken_over_when_it_is_overdue(repo: Repo):
    """Mutant: a claim that never ends."""
    repo.tool("ask")
    dead = repo.machine("dead")
    code = (
        "import json, time\nfrom source.cloudwork import Taker, git\nfrom source.cloudverdict import push, ref, verdict\n"
        "t = Taker('feature', git('rev-parse', 'HEAD').strip())\nassert t.take()\n"
        "[name] = t.names\nprint(t.take())\n"
        "v = verdict(t.commit, 'claim', claim={'by': 'dead', 'until': int(time.time()) - 1})\n"
        "import sys\nsys.argv[1:] and push(v, ref('feature', t.commit, name))\n"
    )

    def die(*args: str) -> None:
        p = subprocess.run(
            [sys.executable, "-c", code, *args],
            cwd=dead,
            env=repo.env | {"PYTHONPATH": str(dead)},
            capture_output=True,
            text=True,
        )
        assert p.returncode == 0 and p.stdout.split()[-1] == "None", p.stdout + p.stderr

    die()
    assert repo.left() == MINE and repo.tool("lint", "feature").returncode == 1, "a claim says nothing about the code"
    p, again = repo.work("m1")
    assert "took" not in p.stdout and int(again) > time.time() + 60, p.stdout + p.stderr
    assert "dead has it" not in repo.tool("status").stdout and repo.tool("status").returncode == 3
    name = f"cloud/green-{repo.verdicts()[0]}"
    late = repo.verdict(name)
    late["claim"]["until"] = 1
    repo.git("switch", "-q", "--detach")
    repo.write("GREEN.json", json.dumps(late))
    repo.commit("overdue")
    repo.git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{name}")
    repo.git("switch", "-q", "feature")
    p, again = repo.work("m2")
    assert "took" in p.stdout and again == "" and repo.tool("status").returncode == 1, p.stdout + p.stderr


def test_a_newer_commit_ends_the_run_of_the_older_one(repo: Repo):
    """Mutant: the gate not looked at while parts run (the machine finishes a commit nobody waits for)."""
    repo.write("tests/test_a.py", "import a\nimport time\n\n\ndef test_a():\n    time.sleep(60 if a.A == 2 else 0)\n")
    repo.commit("slow")
    repo.tool("ask")
    m = repo.machine("m1")
    code = "import sys\nfrom source import cloudgreen, cloudwork\ncloudwork.LOOK_S = 1.0\nsys.exit(cloudgreen.main(sys.argv[1:]))\n"
    run = subprocess.Popen(
        [sys.executable, "-c", code, "work", "feature", "--again", str(repo.dir.parent / "again")],
        cwd=m, env=repo.env | {"PYTHONPATH": str(m)}, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert run.stdout and "took" in run.stdout.readline()
    repo.write("a.py", "A = 3\n")
    repo.commit("newer")
    repo.tool("ask")
    t0 = time.monotonic()
    out, _ = run.communicate(timeout=50)
    assert "moved on" in out and run.returncode == 0 and time.monotonic() - t0 < 40, out
    assert not [p for p in psutil.process_iter(["cwd"]) if p.info["cwd"] == str(m)], (
        "a test of the older commit still runs"
    )


@pytest.mark.parametrize("how", ["killed", "out of memory"])
def test_a_part_that_broke_off_is_red_never_green(repo: Repo, how: str):
    """The kernel's killer takes a process: pytest itself, or one it started while pytest goes on and passes. Mutant: the count of kills not read."""
    if how == "killed":
        repo.write(
            "tests/test_a.py",
            "import os\n\nimport a\n\n\ndef test_a():\n    assert a.A\n\n\ndef test_b():\n    os.kill(os.getpid(), 9)\n",
        )
        repo.commit("dies")
    code = "import itertools, sys\nfrom source import cloudgreen, cloudwork\n"
    code += "n = itertools.count()\ncloudwork.oom_kills = lambda: next(n)\n" if how == "out of memory" else ""
    code += "sys.exit(cloudgreen.main(sys.argv[1:]))\n"
    p = subprocess.run(
        [sys.executable, "-c", code, "run", "feature"], cwd=repo.dir, env=repo.env, capture_output=True, text=True
    )
    assert p.returncode == 1 and "RED tests/test_a.py" in p.stdout, p.stdout + p.stderr
    assert "tests/test_a.py" in repo.left()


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


def test_the_part_plugin_tells_what_ran_and_what_a_shared_fixture_cost(repo: Repo):
    repo.write(
        "tests/test_w.py",
        "import time\n\nimport pytest\n\n\n@pytest.fixture(scope='module', params=['x', 'y'])\ndef world(request):\n    time.sleep(0.3)\n"
        "    return request.param\n\n\ndef test_w(world):\n    pass\n\n\ndef test_free():\n    time.sleep(0.1)\n\n\n"
        "def test_skip():\n    pytest.importorskip('no_such_tool')\n\n\n@pytest.mark.timing\ndef test_timed():\n    pass\n",
    )
    spec = repo.dir.parent / "part.json"

    def run(want: dict) -> dict:
        spec.write_text(json.dumps(want))
        command = ["sh", "tools/test-one.sh", "tests/test_w.py", "-p", "tests.part", "--part", str(spec)]
        subprocess.run(command, cwd=repo.dir, env=repo.env, check=True, capture_output=True)
        return json.loads(Path(f"{spec}.out").read_text())

    f = "tests/test_w.py::"
    whole = run({})
    assert set(whole["tests"]) == {f + "test_w[x]", f + "test_w[y]", f + "test_free"} and whole["skipped"] == [
        f + "test_skip"
    ]
    assert whole["tests"][f + "test_w[x]"][1:] == ["world[0]"] and whole["tests"][f + "test_free"][1:] == []
    assert whole["tests"][f + "test_w[x]"][0] < 0.2 and whole["tests"][f + "test_free"][0] >= 0.1
    assert set(whole["shared"]) == {"world[0]", "world[1]"} and min(whole["shared"].values()) >= 0.3
    one, rest = run({"only": [f + "test_w[x]"]}), run({"but": [f + "test_w[x]", f + "gone"]})
    assert set(one["tests"]) == {f + "test_w[x]"} and set(rest["tests"]) == {f + "test_w[y]", f + "test_free"}
    assert one["all"] == rest["all"] == whole["all"], "every part tells the whole file, without the timing tier"
