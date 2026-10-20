"""The old tsv queue is imported into the journal safely (tools/cloud-queue.sh q_import_legacy), the queue lock is not taken over from a
live holder, and a cancel that arrives after the job's done is a no-op. Nothing here touches a real queue."""

import os
import subprocess
import time

from batch_driver import Batch, Run

OLD = "j1\told\tsha1\t2\t5\tout\told-a\t/d\nj7\told\tsha7\t2\t4\t-\told-b\t/d\n"


def _ids(b):
    return [ln.split()[0] for ln in b.sh("list").stdout.splitlines() if ln.startswith("j") and "HELD" not in ln]


def test_an_old_runner_that_is_alive_keeps_its_files(tmp_path):
    b = Batch(tmp_path)
    b.queue.write_text(OLD)
    (tmp_path / "q.tsv.run").write_text(f"{os.getpid()} {tmp_path}\n")  # a runner of the old format: its pid lives
    assert "queue empty" in b.sh("list").stdout
    assert b.queue.read_text() == OLD and not (tmp_path / "q.tsv.imported").exists() and not b.journal.exists()
    b.sh("list", "--running")  # asking about the run must not import either
    assert b.queue.read_text() == OLD
    (tmp_path / "q.tsv.run").write_text("2147483646 x\n")  # dead pid: the run is over, the file is ours
    assert sorted(_ids(b)) == ["j1", "j7"]
    assert not b.queue.exists() and (tmp_path / "q.tsv.imported").read_text() == OLD


def test_a_batch_status_written_a_moment_ago_also_keeps_the_files(tmp_path):
    b = Batch(tmp_path)
    b.queue.write_text(OLD)
    d = tmp_path / "out" / "batch-20261020T000000Z"
    d.mkdir(parents=True)
    (d / "status").write_text("busy=2 slots=10 running=1 queued=1 t=1\n")  # fresh: some runner is going
    assert "queue empty" in b.sh("list").stdout and b.queue.exists()
    old = time.time() - 600
    os.utime(d / "status", (old, old))  # quiet for 10 minutes: nobody
    assert sorted(_ids(b)) == ["j1", "j7"]


def test_importing_twice_adds_nothing_twice(tmp_path):
    b = Batch(tmp_path)
    b.queue.write_text(OLD)
    assert sorted(_ids(b)) == ["j1", "j7"]
    b.queue.write_text(OLD)  # as if the files had not been moved aside after a crash
    assert sorted(_ids(b)) == ["j1", "j7"] and len(b.events_of("add")) == 2 and len(b.events_of("import")) == 1
    assert not b.queue.exists()


def test_an_imported_id_that_the_journal_has_gets_a_new_one_and_done_rows_show_in_list_done(tmp_path):
    b = Batch(tmp_path)
    b.add("new", 2, 5, "new-a")  # j1 in the journal
    b.queue.write_text(OLD)  # the old tool's j1 is another job
    (tmp_path / "q.done.tsv").write_text("j1\told\tsha9\t2\t3\t-\told-done\t/d\t0\t42\tdone\n")
    ids = _ids(b)
    assert len(ids) == 3 and ids[0] != ids[1] and "j1" in ids  # j1 (new), j7, and the old j1 under a new id: nobody's merged
    cmds = {e[2]: e[8] for e in b.events_of("add")}
    assert cmds["j1"] == "new-a" and sorted(cmds.values()) == ["new-a", "old-a", "old-b", "old-done"]
    done = b.sh("list", "--done").stdout
    assert "exit 0 in 42s" in done and "old" in done
    renamed = [i for i, c in cmds.items() if c in ("old-a", "old-done")]
    assert "j1" not in renamed and len(set(renamed)) == 2 and all(i.startswith("j") for i in renamed)


def test_a_cancel_after_the_job_is_done_is_a_no_op_and_keeps_it_done(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail")
    run = Run(b)
    run.step()
    run.exited("fail")
    run.drain()
    r = b.sh("cancel", "j1")
    assert r.returncode == 0 and "already done" in r.stdout
    assert [d[0] for d in b.done()] == ["j1"] and "exit 7" in b.sh("list", "--done").stdout
    assert b.sh("prio", "j1", "gate").returncode == 0 and b.sh("edit", "j1", "--n", "3").returncode == 2  # an ended job cannot be edited


def test_the_queue_lock_of_a_live_holder_is_not_taken_over_but_a_dead_ones_is(tmp_path):
    b = Batch(tmp_path)
    lock = tmp_path / "q.tsv.lock"
    lock.mkdir()  # held, just now
    p = subprocess.Popen(["bash", "tools/cloud-batch.sh", "add", "a", "HEAD", "2", "5", "out", "x"], env=b.env, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.6)
    assert p.poll() is None and not b.events_of("add")  # waiting for the holder
    lock.rmdir()
    out, err = p.communicate(timeout=30)
    assert p.returncode == 0 and len(b.events_of("add")) == 1, (out, err)
    lock.mkdir()
    old = time.time() - 300
    os.utime(lock, (old, old))  # a holder that died minutes ago
    b.add("b", 2, 5, "y")
    assert len(b.events_of("add")) == 2  # taken over, and the lock released again
    assert not lock.exists()
