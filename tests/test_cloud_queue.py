"""The batch queue as an append-only journal (tools/cloud-queue.sh) and a job's immutable spec (tools/cloud-spec.sh): cancel / hold /
release / prio / edit are events, never edits; the priority orders the runnable jobs; the spec pins the commit and the build
products at add. Driven on the stub runner of batch_driver.py (no AWS, no timers)."""

import subprocess
from pathlib import Path

from batch_driver import Batch, Run


def _repo(path: Path) -> tuple[Path, str]:
    path.mkdir()
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (path / "f.txt").write_text("one\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    return path.resolve(), subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def _ids(b):  # the runnable queue, in the order the scheduler takes it
    return [ln.split()[0] for ln in b.sh("list").stdout.splitlines() if ln.startswith("j") and "HELD" not in ln]


def test_priority_beats_estimate_and_prio_changes_it(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 90, "a", "out", "--prio", "filler")
    b.add("b", 2, 10, "b")
    b.add("c", 2, 5, "c", "out", "--prio", "gate")
    b.add("d", 2, 20, "d", "out", "--prio", "urgent")
    assert _ids(b) == ["j3", "j4", "j2", "j1"]  # gate, urgent, normal, filler: est only breaks ties inside a class
    assert b.sh("prio", "j1", "gate").returncode == 0
    assert _ids(b)[:2] == ["j1", "j3"]  # same class: the longer first
    assert b.sh("prio", "j1", "nonsense").returncode == 2


def test_cancel_and_hold_release_keep_a_job_out_of_the_run(tmp_path):
    b = Batch(tmp_path)
    for cmd in "abc":
        b.add(cmd, 2, 5, cmd)
    assert b.sh("cancel", "j1").returncode == 0 and b.sh("hold", "j2").returncode == 0
    assert _ids(b) == ["j3"] and "HELD" in b.sh("list").stdout
    r = b.sh("cancel", "j1")
    assert r.returncode == 0 and "already cancelled" in r.stdout  # a second cancel (or one after the job's done) is a no-op
    assert b.sh("cancel", "j99").returncode == 2  # an id the queue never had
    run = Run(b)
    run.step()
    run.finish("c")
    run.step()
    assert run.drain() and [s[0] for s in b.starts()] == ["j3"]  # the cancelled and the held one never started
    assert b.sh("release", "j2").returncode == 0 and _ids(b) == ["j2"]
    assert len(b.events_of("cancel")) == 1 and len(b.events_of("hold")) == 1  # events appended, nothing rewritten


def test_edit_is_cancel_plus_add_with_a_new_id(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = b.sh("edit", "j1", "--n", "6", "--est", "40", "--cmd", "z", "--prio", "urgent")
    assert r.returncode == 0 and "j1 -> j2" in r.stdout
    row = b.events_of("add")[1]
    assert row[2:4] == ["j2", "a"] and row[5:8] == ["6", "40", "out"] and row[8] == "z" and row[10] == "2"
    assert _ids(b) == ["j2"] and b.sh("edit", "j1", "--n", "1").returncode == 2
    assert b.sh("edit", "j2", "--n", "x").returncode == 2


def test_done_listing_and_the_journal_survive_a_run(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail")
    run = Run(b)
    run.step()
    run.exited("fail")
    run.drain()
    out = b.sh("list", "--done").stdout
    assert "j1" in out and "exit 7" in out
    assert [e[1] for e in (ln.split("\t") for ln in b.journal.read_text().splitlines())] == ["add", "start", "done"]


def test_retry_requeues_a_failed_job_as_it_was_specified_and_nothing_else(tmp_path):
    """edit refuses a done job: retry re-adds a failed or stalled one under a new id, every field of its spec the same."""
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail")
    b.add("b", 2, 5, "b")
    run = Run(b)
    run.step()
    run.exited("fail")
    run.finish("b")
    run.drain()
    r = b.sh("retry", "j1", "j2", "j9")
    assert r.returncode == 2 and r.stdout.strip() == "retry j1 -> j3", r.stderr  # (2: not every id was queued)
    assert "j2 is not a job that ended failed or stalled (done done)" in r.stderr and "j9" in r.stderr  # an exit 0 and an unknown id: nothing
    adds = b.events_of("add")
    assert adds[2][2] == "j3" and adds[2][3:] == adds[0][3:]
    assert _ids(b) == ["j3"] and b.sh("retry", "j3").returncode == 2 and _ids(b) == ["j3"]  # a pending job is not retried
    r = b.sh("retry", "j1")
    assert r.returncode == 2 and "already queued again as j3" in r.stderr and _ids(b) == ["j3"]  # nor twice


def test_retry_keeps_the_priority_the_job_had_last(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail")
    assert b.sh("prio", "j1", "urgent").returncode == 0
    run = Run(b)
    run.step()
    run.exited("fail")
    run.drain()
    assert b.sh("retry", "j1").returncode == 0 and b.events_of("add")[1][10] == "2"


def test_the_spec_pins_the_commit_and_the_products_and_the_run_ships_exactly_that(tmp_path):
    repo, sha = _repo(tmp_path / "repo")
    pub = tmp_path / "pub.sh"
    pub.write_text('echo "$1" >> "$PUB_LOG"; echo set0123abcd\n')
    b = Batch(tmp_path)
    env = {"SP2_BATCH_SNAPSHOT": "1", "SP2_BATCH_PUBLISH": str(pub), "PUB_LOG": str(tmp_path / "pub.log")}
    r = b.sh("add", "--dir", str(repo), "a", "HEAD", "2", "5", "out", "a", env=env)
    assert r.returncode == 0 and "set0123abcd" in r.stdout, r.stderr
    assert (tmp_path / "pub.log").read_text().strip() == str(repo)  # the products of THAT checkout
    ref = subprocess.run(["git", "-C", str(repo), "rev-parse", f"refs/sp2-spec/{sha}"], capture_output=True, text=True)
    assert ref.stdout.strip() == sha  # kept alive even if the branch moves
    (repo / "f.txt").write_text("two\n")  # the tree changes after the add: @work now is another commit
    r = b.sh("add", "--dir", str(repo), "b", "@work", "2", "5", "out", "b", env=env)
    row = b.events_of("add")[1]
    assert r.returncode == 0 and row[4] != sha and row[12] == "set0123abcd"
    blob = subprocess.run(["git", "-C", str(repo), "show", f"{row[4]}:f.txt"], capture_output=True, text=True).stdout
    assert blob == "two\n"  # the working tree as it was at add
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.strip() == "M f.txt"
    run = Run(b)
    run.step()
    run.drain(finishing=True)
    assert [ln for ln in b.lines() if ln.startswith("A ")] == ["A set0123abcd", "A set0123abcd"]  # cloud-run --assets <set>


def test_a_failed_publish_refuses_the_add(tmp_path):
    repo, _ = _repo(tmp_path / "repo")
    pub = tmp_path / "pub.sh"
    pub.write_text("exit 3\n")
    b = Batch(tmp_path)
    r = b.sh("add", "--dir", str(repo), "a", "HEAD", "2", "5", "out", "a", env={"SP2_BATCH_SNAPSHOT": "1", "SP2_BATCH_PUBLISH": str(pub)})
    assert r.returncode == 2 and "could not publish" in r.stderr and not b.events_of("add")
