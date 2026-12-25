"""source/cloudwork.py: the machines share the work out, each share is run once, and only a run that was whole gets a verdict (in
tests/cloud_box.py's repo)."""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pytest

from tests.cloud_box import MINE, SKIPPED, Repo, slow_file

SELECTED_BY = ("tools/test-one.sh", "tools/node-test.sh", "tests/part.py", "tests/part.mjs")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_two_shards_cover_the_selection_together(repo: Repo):
    for shard in ("1/2", "2/2"):
        repo.tool("run", "feature", "--shard", shard)
    assert repo.left() == [SKIPPED, "tests/test_red.py"]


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


def test_a_machine_learns_what_is_asked_by_itself(repo: Repo):
    """Mutant: the gate's branch taken as the clone has it (a machine that was given only the branch dies on its first look)."""
    repo.git("push", "-q", "origin", "feature")
    m = repo.machine("m1")
    repo.tool("ask")
    p = repo.tool("work", "feature", "--again", str(repo.dir.parent / "again"), at=m)
    assert p.returncode == 0 and "took" in p.stdout, p.stdout + p.stderr
    repo.write("a.py", "A = 3\n")
    repo.commit("not asked")
    repo.git("push", "-q", "origin", "feature")
    p, again = repo.work("m2")
    assert (p.returncode, again) == (0, "") and "nothing is asked for feature" in p.stdout, p.stdout + p.stderr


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


def test_a_page_test_file_has_a_verdict_of_its_own_tests(repo: Repo):
    """Mutants: a skipped test left out of the record, or counted as passed; the file that node reports in place of tests taken for one."""
    head = "import { test, describe } from 'node:test';\n"
    pages = {
        "ok": head + "test('one', () => {});\ntest('one', async (t) => { await t.test('in', () => {}); });\n",
        "mac": head + "test('here', () => {});\ntest('there', { skip: 'a Mac' }, () => {});\n",
        "later": head + "test('here', () => {});\ntest.todo('not yet');\n",
        "open": head + "test('here', () => {});\ntest.todo('not yet', () => { throw new Error('open'); });\n",
        "hides": head + "test('here', () => {});\ndescribe.skip('all of it', () => { test('in', () => {}); });\n",
        "leaves": head + "test('here', () => {});\ntest('gone', () => { process.exit(0); });\n",
        "empty": "",
        "red": head + "test('here', () => {});\ntest('bad', () => { throw new Error('told'); });\n",
        "broken": "not a program\n",
    }
    for name, text in pages.items():
        repo.write(f"tests/{name}.test.mjs", text)
    repo.commit("page tests")
    files = [f"tests/{name}.test.mjs" for name in pages]
    p = repo.tool("run", "feature")
    got = {r["file"]: r for r in repo.verdict(f"cloud/green-feature-{repo.head()}-1of1")["parts"]}
    assert set(files) <= set(got), p.stdout + p.stderr
    assert list(got["tests/ok.test.mjs"]["tests"]) == [f"tests/ok.test.mjs::{n}" for n in ("1 one", "2 in", "3 one")]
    assert got["tests/mac.test.mjs"]["skipped"] == ["tests/mac.test.mjs::2 there"]
    red = {f for f in files if got[f]["rc"]}
    assert red == {"tests/red.test.mjs", "tests/broken.test.mjs"} and "told" in got["tests/red.test.mjs"]["tail"]
    assert repo.tool("left", "feature", *files).stdout.split() == files[1:]


def part(repo: Repo, file: str, want: dict) -> dict:
    """What tests/part.py says of a run of `want` of `file`."""
    spec = repo.dir.parent / "part.json"
    spec.write_text(json.dumps(want))
    command = ["sh", "tools/test-one.sh", file, "-p", "tests.part", "--part", str(spec)]
    subprocess.run(command, cwd=repo.dir, env=repo.env, check=True, capture_output=True)
    return json.loads(Path(f"{spec}.out").read_text())


def test_a_test_that_failed_as_expected_has_run(repo: Repo):
    """Mutant: counted with the skipped ones, so ship runs it again on a Mac (12-25: fourteen plants)."""
    repo.write("tests/test_later.py", "import pytest\n\n\ndef test_later():\n    pytest.xfail('not yet')\n")
    ran = part(repo, "tests/test_later.py", {})
    assert list(ran["tests"]) == ["tests/test_later.py::test_later"] and not ran["skipped"]


def test_the_part_plugin_tells_what_ran_and_what_a_shared_fixture_cost(repo: Repo):
    repo.write(
        "tests/test_w.py",
        "import time\n\nimport pytest\n\n\n@pytest.fixture(scope='module', params=['x', 'y'])\ndef world(request):\n    time.sleep(0.3)\n"
        "    return request.param\n\n\ndef test_w(world):\n    pass\n\n\ndef test_free():\n    time.sleep(0.1)\n\n\n"
        "def test_skip():\n    pytest.importorskip('no_such_tool')\n\n\n@pytest.mark.timing\ndef test_timed():\n    pass\n",
    )
    run = lambda want: part(repo, "tests/test_w.py", want)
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


def test_an_empty_part_keeps_the_files_digest(repo: Repo):
    """Mutant: tools/test-one.sh's timing probe runs with --part too, and its collect-only session overwrites the empty part's answer with the timing tier's, so the file counts as not judged (#2078)."""
    repo.write("tests/test_w.py", "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n")
    f = "tests/test_w.py::"
    whole = part(repo, "tests/test_w.py", {})
    spec = repo.dir.parent / "part.json"
    spec.write_text(json.dumps({"but": [f + "test_a", f + "test_b"]}))
    p = subprocess.run(
        ["sh", "tools/test-one.sh", "tests/test_w.py", "-p", "tests.part", "--part", str(spec)],
        cwd=repo.dir,
        env=repo.env,
        capture_output=True,
        text=True,
    )
    assert p.returncode == 5, p.stdout + p.stderr
    empty = json.loads(Path(f"{spec}.out").read_text())
    assert empty["all"] == whole["all"] and empty["tests"] == {}
