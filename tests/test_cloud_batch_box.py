"""tools/cloud-batch.sh and the box it holds (stub cloud-run.sh / cloud-up.sh, no AWS): the id of a new job, the lease that
keeps the watchdog off between jobs, the slot cap and status under live adds, the batch's own end, a box that went away (resume before a job, requeue of an infra
failure, scheduling paused until it answers). The stubs and helpers are test_cloud_batch.py's."""

from test_cloud_batch import Batch, _done, _peak, _popen, _wait, ups


def test_ids_are_the_highest_ever_used_plus_one_not_a_row_count(tmp_path):
    """The row count + 1 handed out j32 twice once rows had left the queue."""
    b = Batch(tmp_path)
    b.add("a", 1, 1, "1")
    b.add("b", 1, 1, "1")
    b.add("c", 1, 1, "1")
    rows = [ln for ln in b.queue.read_text().splitlines() if not ln.startswith("j2\t")]
    b.queue.write_text("\n".join(rows) + "\n")  # j2 left the queue: 2 rows remain, j1 and j3
    assert b.add("d", 1, 1, "1").startswith("queued j4 ")  # row count + 1 = 3 would collide with j3
    (tmp_path / "q.done.tsv").write_text("j9\tx\tsha\t1\t1\t-\tc\t/d\t0\t1\tdone\n")  # a finished job has the highest id
    assert b.add("e", 1, 1, "1").startswith("queued j10 ")
    b.queue.write_text("#j50 a comment\n")
    assert b.add("f", 1, 1, "1").startswith("queued j10 ")  # comments are not ids (done still holds j9)


def test_the_batch_holds_the_box_with_a_lease_and_ends_with_its_own_finish(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "3")
    assert b.sh("run", env={"SP2_BATCH_LEASE_S": "1"}, timeout=60).returncode == 0
    leases = [ln for ln in b.lines() if ln.startswith("up --lease batch-")]
    assert len(leases) >= 2 and len(set(leases)) == 1, b.lines()  # renewed while the job ran, always the same name
    name = leases[0].split()[-1]
    assert [ln for ln in b.lines() if ln.startswith("up --down")] == [f"up --down --batch-finish {name}"]


def test_keep_releases_the_lease_so_the_watchdog_can_take_the_box(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 1, "0.2")
    assert b.sh("run", "--keep", timeout=60).returncode == 0
    assert any(ln.startswith("up --release batch-") for ln in b.lines()) and not any("--down" in ln for ln in b.lines())


def test_a_job_waits_for_a_box_that_went_away_and_the_batch_resumes_it(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "flag")  # the box disappears while this runs
    b.add("b", 6, 30, "0.2")  # cannot start beside a (10 slots): it starts after, and must find the box back first
    r = b.sh("run", env={"SP2_BATCH_CHECK_S": "0"}, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = b.lines()
    start_a = next(i for i, ln in enumerate(lines) if ln.startswith("S 6 flag"))
    start_b = next(i for i, ln in enumerate(lines) if ln.startswith("S 6 0.2"))
    assert "up" in lines[start_a:start_b], lines  # cloud-up (which resumes a stopped box) ran once the box was gone, before b started
    assert {d[0]: d[8] for d in _done(tmp_path)} == {"j1": "0", "j2": "0"}


def test_a_job_that_fails_69_fast_is_the_box_so_it_is_requeued_and_runs_again(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "infra1")  # the first try exits 69 at once and takes the box down; the second finds it resumed
    r = b.sh("run", env={"SP2_BATCH_CHECK_S": "0", "SP2_BATCH_RETRY_S": "1"}, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "is the box, not the job: requeued (1/2)" in r.stdout
    assert len([ln for ln in b.lines() if ln.startswith("S ")]) == 2
    done = _done(tmp_path)
    assert len(done) == 1 and done[0][8] == "0"  # one row: the infra failure was never recorded
    assert ups(b) == ["up", "up", "up --down"]  # boot, the resume before the retry, the end


def test_a_job_that_keeps_failing_69_is_requeued_twice_then_recorded_failed(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail69")
    r = b.sh("run", env={"SP2_BATCH_CHECK_S": "0", "SP2_BATCH_RETRY_S": "1"}, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len([ln for ln in b.lines() if ln.startswith("S ")]) == 3  # the try and 2 requeues
    assert [d[8] for d in _done(tmp_path)] == ["69"]


def test_exit_69_after_a_long_wall_with_the_box_up_is_the_jobs_own_failure(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail69")
    r = b.sh("run", env={"SP2_BATCH_INFRA_S": "0"}, timeout=60)  # "fast" = under 0 s: never; the box answers --check
    assert r.returncode == 0, r.stdout + r.stderr
    assert len([ln for ln in b.lines() if ln.startswith("S ")]) == 1 and [d[8] for d in _done(tmp_path)] == ["69"]


def test_a_box_that_does_not_come_back_pauses_scheduling_instead_of_failing_the_queue(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "flagstay")  # the box goes away and a plain `up` cannot bring it back
    b.add("b", 6, 30, "0.2")
    p = _popen(b, env={"SP2_BATCH_CHECK_S": "0", "SP2_BATCH_RETRY_S": "1"})
    assert _wait(lambda: sum(ln == "up" for ln in b.lines()) >= 3, 20)  # boot, then it keeps trying
    assert not any(ln.startswith("S 6 0.2") for ln in b.lines())  # b waits
    (tmp_path / "box" / "stay").unlink()
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    assert "scheduling paused" in out and "scheduling resumes" in out
    assert [d[8] for d in _done(tmp_path)] == ["0", "0"]


def test_slot_cap_holds_under_live_adds(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 9, "1.5")
    p = _popen(b)
    assert _wait(lambda: any(ln.startswith("S") for ln in b.lines()))
    for owner, n in (("b", 6), ("c", 4), ("d", 4), ("e", 6)):
        b.add(owner, n, 5, "0.4")
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    ev = [ln.split() for ln in b.lines()]
    assert len([e for e in ev if e[0] == "S"]) == 5 and _peak(ev) <= 10
    assert not [ln for ln in b.queue.read_text().splitlines() if ln.strip()]


def test_status_running_list_and_the_underuse_nudge(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "7")  # 2 of 10 slots for 7 s; a "minute" is 1 s here, so the nudge fires after > 3 s
    p = _popen(b, env={"SP2_BATCH_MIN_S": "1"})
    assert _wait(lambda: any(ln.startswith("S") for ln in b.lines()))
    assert _wait(lambda: (b.run_dir() / "status").exists())
    assert "busy=2 slots=10" in (b.run_dir() / "status").read_text()
    out = b.sh("list", "--running").stdout
    assert "busy 2/10 slots, 1 running, 0 queued" in out and "j1" in out and "elapsed" in out
    log, _ = p.communicate(timeout=60)
    assert "cloud-batch: box underused (busy 2/10): add jobs" in log
    assert "no run in progress" in b.sh("list", "--running").stdout
