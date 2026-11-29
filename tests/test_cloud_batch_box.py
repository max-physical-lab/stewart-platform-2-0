"""tools/cloud-batch.sh and the box it holds (stub cloud-run.sh / cloud-up.sh, no AWS), driven tick by tick on a fake clock
(batch_driver.py: nothing here waits for time to pass): the id of a new job, the lease that keeps the watchdog off between jobs, the
batch's own end, a box that went away (resume before a job, requeue of an infra failure, scheduling paused until it answers), wide
jobs that must not starve, the slot cap and the status under live adds. The scheduler's basics are test_cloud_batch.py."""

from batch_driver import Batch, Run


def _leases(b):
    return [ln for ln in b.lines() if ln.startswith("up --lease batch-")]


def test_ids_are_the_highest_ever_used_plus_one_not_a_row_count(tmp_path):
    """The row count + 1 handed out j32 twice once rows had left the queue."""
    b = Batch(tmp_path)
    for cmd in "abc":
        b.add(cmd, 1, 1, cmd)
    assert b.sh("cancel", "j2").returncode == 0  # j2 left the queue: 2 jobs remain, j1 and j3
    assert b.add("d", 1, 1, "d").startswith("queued j4 ")  # row count + 1 = 3 would collide with j3
    (tmp_path / "q.done.tsv").write_text("j9\tx\tsha\t1\t1\t-\tc\t/d\t0\t1\tdone\n")  # an old tool's file: a finished job has the highest id
    assert b.add("e", 1, 1, "e").startswith("queued j10 ")
    b.queue.write_text("#j50 a comment\n")
    assert b.add("f", 1, 1, "f").startswith("queued j11 ")  # comments are not ids; nothing ever reuses one


def test_the_batch_holds_the_box_with_a_lease_and_ends_with_its_own_finish(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b, env={"SP2_BATCH_LEASE_S": "60"})
    r.step()
    r.until(lambda: len(_leases(b)) >= 1, "the first lease")
    r.step(61)  # a minute on: renewed again (in the background)
    r.until(lambda: len(_leases(b)) >= 2, "the renewal")
    r.finish("a")
    r.drain()
    leases = _leases(b)
    assert len(set(leases)) == 1  # always the same name
    assert [ln for ln in b.lines() if ln.startswith("up --down")] == [f"up --down --batch-finish {leases[0].split()[-1]}"]


def test_a_job_waits_for_a_box_that_went_away_and_the_batch_resumes_it(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "down:a")  # the box disappears as this starts
    b.add("b", 6, 30, "b")  # cannot start beside a (10 slots)
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0"})
    r.step()
    r.step()
    assert b.ups() == ["up", "up"]  # boot, then cloud-up (which resumes a stopped box) the moment --check failed
    r.finish("down:a")
    r.step()
    assert [s[2] for s in b.starts()] == ["down:a", "b"]
    r.finish("b")
    r.drain()
    assert b.exit_codes() == {"j1": "0", "j2": "0"}


def test_a_job_that_fails_69_fast_is_the_box_so_it_is_requeued_and_runs_again(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "once69:a")  # the first try takes the box down and exits 69 at once; the second finds it resumed
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0"})
    r.step()
    r.exited("once69:a")
    r.step()
    assert len(b.starts()) == 2  # requeued and started again within the same tick (the resume came first)
    r.finish("once69:a")
    out = r.drain()
    assert "is the box, not the job: requeued (1/2)" in out
    assert b.exit_codes() == {"j1": "0"} and len(b.done()) == 1  # the infra failure was never recorded
    assert b.ups() == ["up", "up", "up --down"]  # boot, the resume before the retry, the end


def test_a_job_that_keeps_failing_69_is_requeued_twice_then_recorded_failed(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "fail69")
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0"})
    r.step()
    for _ in range(3):
        r.exited("fail69")
        if not r.step():
            break
    assert len(b.starts()) == 3 and b.exit_codes() == {"j1": "69"}  # the try and 2 requeues


def test_exit_69_after_a_long_wall_with_the_box_up_is_the_jobs_own_failure(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "late")
    r = Run(b)
    r.step()
    r.finish("late", rc=69)  # ... after 100 fake seconds (INFRA_S is 60) and the box answers --check
    assert not r.step(100)
    assert len(b.starts()) == 1 and b.exit_codes() == {"j1": "69"}


def test_a_job_whose_box_restarted_under_it_is_requeued_without_spending_a_retry(tmp_path):
    """r5 (10-20): the box's hard cap stopped it 4 h after its boot under a live batch; the running jobs were killed as stalled and recorded
    failed. A box that answers with an uptime shorter than a job's wall restarted under it: any exit is the box's, and costs no retry."""
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b)
    r.step()
    (b.state / "uptime").write_text("50\n")
    for _ in range(3):  # more than SP2_BATCH_RETRIES (2): none is spent
        r.step(100)
        r.finish("a", rc=1)
        (b.state / "finish.a").unlink()
        assert r.step()
    (b.state / "uptime").write_text("999999\n")
    r.finish("a")
    out = r.drain()
    assert out.count("the box restarted under it (up 50s), not the job: requeued, no retry spent") == 3
    assert len(b.starts()) == 4 and b.exit_codes() == {"j1": "0"} and len(b.done()) == 1
    assert sorted(p.name for p in (tmp_path / "out").glob("*/j1.box*.log")) == ["j1.box1.log", "j1.box2.log", "j1.box3.log"]


def test_free_requeues_are_bounded_then_a_restart_counts_like_any_box_failure(tmp_path):
    """A job that takes the box down with it every time (OOM, panic) must not rerun forever: past SP2_BATCH_FREE it spends retries."""
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b, env={"SP2_BATCH_FREE": "1"})
    r.step()
    (b.state / "uptime").write_text("50\n")
    for _ in range(4):
        r.step(100)
        r.finish("a", rc=1)
        (b.state / "finish.a").unlink()
        if not r.step():
            break
    out = r.drain()
    assert "no retry spent (1/1)" in out and "requeued (2/2)" not in out  # exit 1 with the box up after the free one: the job's own failure
    assert len(b.starts()) == 2 and b.exit_codes() == {"j1": "1"}


def test_a_box_that_does_not_come_back_pauses_scheduling_instead_of_failing_the_queue(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "downstay:a")  # the box goes away and a plain `up` cannot bring it back
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0", "SP2_BATCH_RETRY_S": "1"})
    r.step()
    b.add("b", 2, 30, "b")  # would fit beside a, if there were a box
    for _ in range(3):
        r.step(1)  # each retries cloud-up and fails
        assert [s[0] for s in b.starts()] == ["j1"]  # nothing starts
    assert b.ups().count("up") >= 4
    (b.state / "stay").unlink()
    r.step(1)  # the next retry resumes it
    assert [s[0] for s in b.starts()] == ["j1", "j2"]
    r.finish("downstay:a", "b")
    out = r.drain()
    assert "scheduling paused" in out and "scheduling resumes" in out and b.exit_codes() == {"j1": "0", "j2": "0"}


def test_a_wide_job_is_not_starved_by_a_stream_of_narrow_ones(tmp_path):
    """40 slots, one n=24 and ten n=8. LPT puts the (longer-estimate) n=8 jobs first and 5 fill the box; every n=8 that ended used to
    be replaced by the next n=8, so the n=24 waited for all ten. With the head reserved it starts as soon as 3 of the 5 are done."""
    b = Batch(tmp_path)
    for i in range(10):
        b.add("n8", 8, 10, f"n8-{i}")
    b.add("wide", 24, 5, "wide")
    r = Run(b, "--slots", "40")
    r.step()
    r.step()
    r.step()  # the wide job has not fit for 2+ ticks: it is the head
    r.finish("n8-0")
    r.step()  # one n=8 ended: 8 slots free, but the head needs them (a new n=8 would take them: busy + 8 + 24 > 40)
    assert [s[2] for s in b.starts()] == [f"n8-{i}" for i in range(5)]
    r.finish("n8-1", "n8-2")
    r.step()  # busy 16: the head fits
    assert b.starts()[5][2] == "wide", b.starts()
    r.drain(finishing=True)
    assert max(int(s[3].split("=")[1]) for s in b.starts()) <= 40 and len(b.starts()) == 11
    assert sorted(b.exit_codes().values()) == ["0"] * 11


def test_a_narrow_job_that_ends_before_the_head_can_start_still_backfills(tmp_path):
    """Conservative backfill: two n=16 hold 32 of 40 slots and the n=24 head waits for them (est 30 min). A long n=8 (est 50 min)
    added meanwhile would still be running when the head could start, so it waits behind the head; a short one (est 1 min) takes the
    8 free slots now instead of leaving them idle."""
    b = Batch(tmp_path)
    b.add("a", 16, 30, "a")
    b.add("b", 16, 30, "b")
    b.add("head", 24, 20, "head")
    r = Run(b, "--slots", "40")
    for _ in range(3):
        r.step()  # the head has not fit for 2+ ticks
    b.add("long", 8, 50, "long")
    b.add("short", 8, 1, "short")
    r.step()
    assert [s[2] for s in b.starts()] == ["a", "b", "short"], b.starts()
    r.finish("a", "b")
    r.step()  # busy 8: the head fits, and the long one behind it
    assert [s[2] for s in b.starts()][3:] == ["head", "long"]
    r.drain(finishing=True)
    assert sorted(b.exit_codes().values()) == ["0"] * 5


def test_slot_cap_holds_under_live_adds(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 9, "a")
    r = Run(b)
    r.step()
    for owner, n in (("b", 6), ("c", 4), ("d", 4), ("e", 6)):
        b.add(owner, n, 5, owner)
    r.drain(finishing=True)
    assert len(b.starts()) == 5 and max(int(s[3].split("=")[1]) for s in b.starts()) <= 10
    assert len(b.done()) == 5 and "queue empty" in b.sh("list").stdout


def test_status_running_list_and_the_underuse_nudge(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")  # 2 of 10 slots; a "minute" is 1 fake second, so the nudge fires after > 3 s
    r = Run(b, env={"SP2_BATCH_MIN_S": "1"})
    r.step()
    assert "busy=2 slots=10" in (b.run_dir() / "status").read_text()
    out = b.sh("list", "--running").stdout
    assert "busy 2/10 slots, 1 running, 0 queued" in out and "j1" in out and "elapsed" in out
    for _ in range(5):
        r.step(1)
    r.finish("a")
    log = r.drain()
    assert "cloud-batch: box underused (busy 2/10): add jobs" in log
    assert "no run in progress" in b.sh("list", "--running").stdout


def test_a_box_without_the_override_gets_the_prep_on_the_same_box_and_the_job_runs_there(tmp_path):
    """cloud-up --check exits 4 on a box with no needrestart override (a box started before tools/cloud-prep.sh). The gate runs a plain
    cloud-up on that box, whose prep installs the override, and the next job runs there: no -t, no --down, no replacement."""
    b = Batch(tmp_path)
    b.add("a", 6, 40, "a")
    b.add("b", 6, 30, "b")  # cannot start beside a: the gate runs each tick while it waits
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0"})
    r.step()
    assert [s[0] for s in b.starts()] == ["j1"]
    (b.state / "nooverride").write_text("")
    r.step(1)
    assert b.ups() == ["up", "up"], b.ups()  # the boot, then the plain cloud-up that the exit 4 sent the gate to
    assert not (b.state / "nooverride").exists()
    r.finish("a")
    r.step()
    assert [s[0] for s in b.starts()] == ["j1", "j2"]
    r.finish("b")
    r.drain()
    assert b.exit_codes() == {"j1": "0", "j2": "0"} and b.ups() == ["up", "up", "up --down"]

def test_a_restart_that_lost_the_override_requeues_the_job_free_and_the_prep_runs_on_the_same_box(tmp_path):
    """A box restarted under a job (uptime 50 s) that also has no override: the job is requeued without a retry (exit 4 is an answer, not a
    missing box), and the next start finds the override after the plain cloud-up's prep."""
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b, env={"SP2_BATCH_CHECK_S": "0"})
    r.step()
    (b.state / "uptime").write_text("50\n")
    (b.state / "nooverride").write_text("")
    r.finish("a", rc=1)
    (b.state / "finish.a").unlink()
    assert r.step(100)
    r.finish("a")
    out = r.drain()
    assert out.count("the box restarted under it (up 50s), not the job: requeued, no retry spent") == 1
    assert b.ups() == ["up", "up", "up --down"] and b.exit_codes() == {"j1": "0"} and len(b.starts()) == 2
