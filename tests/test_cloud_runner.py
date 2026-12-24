"""tools/cloud-runner.sh: one line starts a cloud machine, it judges what is asked, commit after commit, and ends by itself.
The machine is a clone of a temp origin; npm is a stub, `sleep` is short, `uv` runs this interpreter, the rest is real (tests/cloud_box.py Repo)."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from source.cloudgreen import GIVE_UP_S
from tests.cloud_box import ROOT, SKIPPED, Repo

SELECTED_BY = ("tools/cloud-runner.sh", "tools/test-one.sh", "tests/part.py")


class CloudSession:
    def __init__(self, tmp: Path):
        self.repo = Repo(tmp)
        self.repo.git("push", "-q", "origin", "feature")
        self.dir, bin_ = self.repo.machine("machine"), tmp / "bin"
        (bin_ / "npm").write_text(
            f'#!/bin/sh\necho booted >> "{tmp}/boots"\n[ ! -e broken.txt ] || {{ echo no products; exit 1; }}\n'
        )
        (bin_ / "sleep").write_text("#!/bin/sh\nexec /bin/sleep 0.2\n")
        for f in ("npm", "sleep"):
            (bin_ / f).chmod(0o755)
        self.run_dir, self.boots = tmp / "run", tmp / "boots"
        self.env = self.repo.env | {"PYTHONPATH": str(self.dir), "RUN_DIR": str(self.run_dir), "IDLE_S": "8"}

    def __call__(self, *args: str, rc: int = 0) -> str:
        p = subprocess.run(
            ["sh", str(ROOT / "tools/cloud-runner.sh"), *args],
            cwd=self.dir,
            env=self.env,
            capture_output=True,
            text=True,
        )
        assert p.returncode == rc, p.stdout + p.stderr
        return p.stdout + p.stderr

    def until(self, what: str, seconds: float = 40) -> str:
        end = time.monotonic() + seconds
        while what not in (log := (self.run_dir / "log").read_text()):
            assert time.monotonic() < end, f"{what!r} not in\n{log}"
            time.sleep(0.1)
        return log


@pytest.fixture
def session(tmp_path: Path) -> CloudSession:
    return CloudSession(tmp_path)


def test_a_serving_machine_judges_each_commit_asked_and_ends_when_nothing_comes(session: CloudSession):
    repo = session.repo
    assert "started" in session("start", "serve")
    session.until("main")  # it gets warm on main while nothing is asked
    assert "going on" in session("start", "serve", rc=1), "two runs in one checkout"
    assert repo.tool("ask").returncode == 0
    session.until("1 red ['tests/test_red.py']")
    repo.write("b.py", "B = 3\n")
    repo.commit("worse")
    assert repo.tool("ask").returncode == 0
    session.until("2 red ['tests/test_b.py', 'tests/test_red.py']")
    s = repo.tool("status")
    assert s.returncode == 1 and "RED tests/test_b.py" in s.stdout, s.stdout
    assert "ENDED rc=0" in session("wait")
    said = session("report")
    assert "nothing asked for 8 s" in said and "busy" in said and "ready" in said and "pushed at" in said, said
    assert session.boots.read_text().count("booted") == 3, "main, and once for each commit"
    session("start", "serve")  # as a machine that joins when every share is taken
    assert "ENDED rc=0" in session("wait")
    said = session("report")
    assert "main " in said and "feature" not in said, "it gets warm on main, not ready for a commit it has no share of"


def test_a_machine_with_other_work_is_kept_only_while_a_share_has_no_machine(session: CloudSession):
    """Mutants: a share another machine runs, or one that is judged, taken for work (the machine gets ready for nothing); a machine that is
    overdue waited for for ever."""
    repo = session.repo
    session("judge", rc=1)
    repo.tool("ask")
    code = (
        "import sys\nfrom source import cloudwork as w\nfrom source.cloudverdict import push, ref, verdict\n"
        "t = w.Taker('feature', w.git('rev-parse', 'HEAD').strip())\n[name] = t.names\n"
        "claim = {'by': 'other', 'until': int(sys.argv[1])}\n"
        "assert push(verdict(t.commit, 'claim', claim=claim), ref('feature', t.commit, name))\n"
    )
    other = repo.machine("other")
    env = repo.env | {"PYTHONPATH": str(other)}
    later = int(time.time()) + 3600
    subprocess.run([sys.executable, "-c", code, str(later)], cwd=other, env=env, check=True)
    session("judge", rc=1)
    assert not session.boots.exists(), "it got ready for a commit it had no share of"
    [mark] = (session.run_dir / "judged").iterdir()
    assert mark.read_text() == f"{later}\n", "when the other machine is overdue it looks again"
    subprocess.run([sys.executable, "-c", code, "1"], cwd=other, env=env, check=True)
    mark.write_text("1\n")
    assert "1 red ['tests/test_red.py']" in session("judge")
    session("judge", rc=1)
    assert session.boots.read_text().count("booted") == 1


def test_the_oldest_ask_is_judged_first_and_a_branch_that_is_gone_never(session: CloudSession):
    """Mutants: the newest first (what is to land next waits for what was asked last); the ask of a branch that has landed taken for open."""
    repo = session.repo
    for branch in ("landed", "feature", "second"):
        if branch != "feature":
            repo.git("switch", "-q", "-C", branch, "feature")
            repo.write("b.py", f"B = 2  # {branch}\n")
            repo.commit(branch)
        repo.git("switch", "-q", branch)
        assert repo.tool("ask").returncode == 0
    repo.git("push", "-q", "origin", "--delete", "landed")
    said = [session("judge"), session("judge")]
    assert [s.split()[2] for s in said] == ["feature", "second"], said
    session("judge", rc=1)
    assert not [v for v in repo.verdicts() if "landed" in v]


def test_an_ask_that_was_left_is_no_work_until_it_is_asked_again(session: CloudSession):
    """12-25: the first machine that looked at the gate between two jobs found a proof branch of three hours before, 33 of its 38 shares open.
    Mutants: an ask that never ends; a commit that was asked before, not asked again."""
    long_ago = f"import sys, time\nnow = time.time\ntime.time = lambda: now() - {GIVE_UP_S + 1}\n"
    ask = f"{long_ago}from source import cloudgreen\nsys.exit(cloudgreen.main(['ask']))\n"
    subprocess.run([sys.executable, "-c", ask], cwd=session.repo.dir, env=session.repo.env, check=True)
    session("judge", rc=1)
    assert not session.boots.exists()
    assert "asked for" in session.repo.tool("ask").stdout
    assert "1 red ['tests/test_red.py']" in session("judge")


def test_a_machine_that_cannot_get_ready_says_so_where_the_asker_looks(session: CloudSession):
    """Mutant: the failed bootstrap ignored (every test of the branch goes red without its products)."""
    session.repo.write("broken.txt", "")
    session.repo.commit("no products fit")
    session.repo.tool("ask")
    session("start", "serve")
    session.until("no products")
    assert "ENDED" in session("wait")
    s = session.repo.tool("status")
    assert s.returncode == 3 and "could not get ready" in s.stdout and "no products" in s.stdout, s.stdout


def test_one_share_or_one_command_without_an_ask(session: CloudSession):
    repo = session.repo
    session("start", "shard", "feature", "1/1")
    assert "ENDED rc=1" in session("wait"), "test_red"
    assert repo.left() == [SKIPPED, "tests/test_red.py"]
    session("start", "shard", "feature", "lint")
    assert "ENDED rc=0" in session("wait")
    session("start", "cmd", "feature", "hello", 'cat a.py; echo more > "$OUT/more.txt"; exit 3')
    assert "ENDED rc=3" in session("wait")
    repo.git("fetch", "-q", "origin")
    show = lambda f: repo.git("show", f"origin/review/run-hello:run-out/{f}")
    assert (show("rc"), show("log"), show("more.txt")) == ("3", "A = 2", "more")
